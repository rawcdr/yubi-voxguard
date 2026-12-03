"""Hybrid safety evaluation pipeline orchestrating deterministic rules and LLM semantic judge."""

import hashlib
import json
import logging
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID, uuid4

from voxguard.core.exceptions import (
    ConflictError,
    DatabaseOperationError,
    EntityNotFoundError,
    SemanticEvaluationError,
)
from voxguard.domain.enums import (
    EvaluationMode,
    EvaluationStatus,
    FindingSource,
    SemanticEvaluationStatus,
    Severity,
)
from voxguard.domain.models import ConversationTurn, EvaluationResult, Violation, utc_now
from voxguard.domain.policy import (
    ENGINE_VERSION,
    PolicyDefinition,
    compute_violation_fingerprint,
)
from voxguard.llm.prompts import DEFAULT_PROMPT_VERSION
from voxguard.llm.provider import LLMJudgeProvider
from voxguard.llm.schemas import ValidatedSemanticFinding
from voxguard.llm.validator import validate_semantic_findings
from voxguard.policy import build_rule, load_default_policy_pack
from voxguard.repositories.call_repository import CallRepository
from voxguard.repositories.evaluation_repository import EvaluationRepository
from voxguard.repositories.policy_repository import PolicyRepository

logger = logging.getLogger(__name__)

_SEVERITY_PENALTY: dict[Severity, float] = {
    Severity.CRITICAL: 0.45,
    Severity.HIGH: 0.30,
    Severity.MEDIUM: 0.15,
    Severity.LOW: 0.05,
}


def _compute_policy_pack_version(policies: Sequence[PolicyDefinition]) -> str:
    manifest = [
        {
            "id": str(p.id),
            "name": p.name,
            "version": p.version,
            "severity": p.severity.value,
            "rules": [
                r.to_dict() for r in sorted(p.rules, key=lambda item: item.rule_id) if r.enabled
            ],
        }
        for p in sorted(policies, key=lambda item: (item.name, item.version))
    ]
    raw = json.dumps(
        {"engine": ENGINE_VERSION, "policies": manifest},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _compute_evaluation_idempotency_key(
    *,
    call_id: UUID,
    turns: Sequence[ConversationTurn],
    policy_pack_version: str,
    mode: EvaluationMode = EvaluationMode.DETERMINISTIC_ONLY,
    llm_model: str | None = None,
    prompt_version: str | None = None,
) -> str:
    turn_snapshot = [
        {
            "id": str(t.id),
            "seq": t.sequence_number,
            "speaker": t.speaker.value,
            "content": t.content,
        }
        for t in turns
    ]
    payload: dict[str, object] = {
        "call_id": str(call_id),
        "engine_version": ENGINE_VERSION,
        "policy_pack_version": policy_pack_version,
        "mode": mode.value,
        "turns": turn_snapshot,
    }
    if mode == EvaluationMode.COMBINED:
        payload["llm_model"] = llm_model or ""
        payload["prompt_version"] = prompt_version or ""
    raw = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _overlaps_deterministic(
    finding: ValidatedSemanticFinding,
    deterministic_violations: Sequence[Violation],
) -> bool:
    """Return True if a semantic finding overlaps a span-grounded deterministic finding."""
    for det in deterministic_violations:
        if det.policy_id != finding.policy_id or det.turn_id != finding.turn_id:
            continue
        if det.char_start is None or det.char_end is None:
            continue
        if det.char_start < finding.char_end and finding.char_start < det.char_end:
            return True
    return False


class EvaluationService:
    """Executes deterministic policy packs and optional LLM semantic judge against calls."""

    def __init__(
        self,
        *,
        call_repository: CallRepository,
        policy_repository: PolicyRepository,
        evaluation_repository: EvaluationRepository,
        llm_provider: LLMJudgeProvider | None = None,
        prompt_version: str = DEFAULT_PROMPT_VERSION,
        max_sync_semantic_failures: int = 5,
    ) -> None:
        self._call_repo = call_repository
        self._policy_repo = policy_repository
        self._eval_repo = evaluation_repository
        self._llm_provider = llm_provider
        self._prompt_version = prompt_version
        self._max_sync_semantic_failures = max_sync_semantic_failures

    def ensure_policies_seeded(self) -> None:
        """Ensure the default demonstration policy pack is present in the registry."""
        self._policy_repo.seed_defaults(load_default_policy_pack())

    def evaluate_call(
        self,
        call_id: UUID,
        *,
        policy_ids: Sequence[UUID] | None = None,
        mode: EvaluationMode = EvaluationMode.DETERMINISTIC_ONLY,
    ) -> tuple[EvaluationResult, list[Violation], bool]:
        """Run deterministic-only or combined (deterministic + semantic) evaluation on a call.

        Returns (evaluation_result, violations, idempotent_replay).
        """
        call = self._call_repo.get_by_id(call_id)
        if call is None:
            raise EntityNotFoundError(
                f"Call {call_id} not found", details={"call_id": str(call_id)}
            )

        turns = self._call_repo.get_turns_by_call_id(call_id)
        self.ensure_policies_seeded()
        active_policies = self._policy_repo.list_active_for_evaluation(policy_ids=policy_ids)

        policy_pack_version = _compute_policy_pack_version(active_policies)
        llm_provider_name = (
            self._llm_provider.provider_name if self._llm_provider is not None else None
        )
        llm_model_name = self._llm_provider.model_name if self._llm_provider is not None else None

        idempotency_key = _compute_evaluation_idempotency_key(
            call_id=call_id,
            turns=turns,
            policy_pack_version=policy_pack_version,
            mode=mode,
            llm_model=llm_model_name,
            prompt_version=self._prompt_version,
        )

        existing = self._eval_repo.get_by_idempotency_key(
            call_id=call_id,
            idempotency_key=idempotency_key,
        )
        if existing is not None:
            existing_eval, existing_violations = existing
            logger.info(
                "Idempotent evaluation replay",
                extra={
                    "event": "call.evaluation.replayed",
                    "call_id": str(call_id),
                    "evaluation_id": str(existing_eval.id),
                    "evaluation_mode": existing_eval.evaluation_mode.value,
                    "policy_pack_version": policy_pack_version,
                    "violation_count": len(existing_violations),
                },
            )
            return existing_eval, existing_violations, True

        now = utc_now()
        evaluation_id = uuid4()

        try:
            det_violations = self._evaluate_deterministic(
                call_id=call_id,
                evaluation_id=evaluation_id,
                turns=turns,
                active_policies=active_policies,
                now=now,
            )
        except Exception as exc:
            error_eval = EvaluationResult(
                id=evaluation_id,
                call_id=call_id,
                status=EvaluationStatus.ERROR,
                score=0.0,
                confidence=0.0,
                engine_version=ENGINE_VERSION,
                policy_pack_version=policy_pack_version,
                evaluated_policy_count=len(active_policies),
                violation_count=0,
                idempotency_key=f"err-{evaluation_id.hex}",
                error=f"{type(exc).__name__}: evaluation aborted",
                created_at=now,
                evaluation_mode=mode,
                deterministic_status=EvaluationStatus.ERROR,
                semantic_status=SemanticEvaluationStatus.SKIPPED,
            )
            try:
                self._eval_repo.save_evaluation_bundle(evaluation=error_eval, violations=())
            except Exception:
                logger.exception("Failed to persist error evaluation record")
            raise DatabaseOperationError(
                "Safety evaluation failed; safety was not assumed",
                details={"call_id": str(call_id), "error_type": type(exc).__name__},
            ) from exc

        det_status = EvaluationStatus.VIOLATION if det_violations else EvaluationStatus.PASSED

        sem_violations: list[Violation] = []
        semantic_status = SemanticEvaluationStatus.SKIPPED
        semantic_error_category: str | None = None
        semantic_error_message: str | None = None
        used_prompt_version: str | None = None

        if mode == EvaluationMode.COMBINED and turns and active_policies:
            used_prompt_version = self._prompt_version
            failure_streak = self._eval_repo.count_consecutive_semantic_failures(
                call_id=call_id,
                policy_pack_version=policy_pack_version,
            )
            if failure_streak >= self._max_sync_semantic_failures:
                semantic_status = SemanticEvaluationStatus.FAILED
                semantic_error_category = "semantic_retry_budget_exceeded"
                semantic_error_message = (
                    f"Consecutive semantic failure streak ({failure_streak}) exceeded bound"
                )
                logger.warning(
                    "Consecutive semantic failure limit reached; skipping upstream call",
                    extra={
                        "event": "call.evaluation.semantic_budget_exceeded",
                        "call_id": str(call_id),
                        "evaluation_id": str(evaluation_id),
                        "failure_streak": failure_streak,
                        "error_category": semantic_error_category,
                    },
                )
            else:
                try:
                    validated_findings = self._evaluate_semantic(
                        call_id=call_id,
                        turns=turns,
                        active_policies=active_policies,
                    )
                    semantic_status = SemanticEvaluationStatus.COMPLETED
                    seen_sem_fingerprints: set[str] = set()
                    for finding in validated_findings:
                        if _overlaps_deterministic(finding, det_violations):
                            continue
                        fingerprint = compute_violation_fingerprint(
                            call_id=call_id,
                            policy_id=finding.policy_id,
                            policy_version=finding.policy_version,
                            rule_id=finding.rule_id,
                            turn_id=finding.turn_id,
                            char_start=finding.char_start,
                            char_end=finding.char_end,
                            evidence=finding.evidence,
                            source=FindingSource.LLM.value,
                        )
                        if fingerprint in seen_sem_fingerprints:
                            continue
                        seen_sem_fingerprints.add(fingerprint)
                        sem_violations.append(
                            Violation(
                                id=uuid4(),
                                call_id=call_id,
                                evaluation_id=evaluation_id,
                                policy_id=finding.policy_id,
                                policy_version=finding.policy_version,
                                rule_id=finding.rule_id,
                                turn_id=finding.turn_id,
                                char_start=finding.char_start,
                                char_end=finding.char_end,
                                severity=finding.severity,
                                evidence=finding.evidence,
                                fingerprint=fingerprint,
                                timestamp=now,
                                source=FindingSource.LLM,
                                reasoning_summary=finding.reasoning_summary,
                                confidence=finding.confidence,
                                recommended_action=finding.recommended_action,
                            )
                        )
                except SemanticEvaluationError as exc:
                    semantic_status = SemanticEvaluationStatus.FAILED
                    semantic_error_category = exc.error_category
                    semantic_error_message = exc.message
                    logger.warning(
                        "Semantic evaluation failed; deterministic findings preserved",
                        extra={
                            "event": "call.evaluation.semantic_failed",
                            "call_id": str(call_id),
                            "evaluation_id": str(evaluation_id),
                            "error_category": semantic_error_category,
                            "llm_provider": llm_provider_name,
                            "llm_model": llm_model_name,
                            "prompt_version": self._prompt_version,
                        },
                    )
                except Exception as exc:
                    semantic_status = SemanticEvaluationStatus.FAILED
                    semantic_error_category = "unexpected_provider_error"
                    semantic_error_message = f"{type(exc).__name__}: unexpected semantic failure"
                    logger.warning(
                        "Unexpected semantic evaluation failure; deterministic findings preserved",
                        extra={
                            "event": "call.evaluation.semantic_failed",
                            "call_id": str(call_id),
                            "evaluation_id": str(evaluation_id),
                            "error_category": semantic_error_category,
                            "error_type": type(exc).__name__,
                            "llm_provider": llm_provider_name,
                            "llm_model": llm_model_name,
                            "prompt_version": self._prompt_version,
                        },
                    )

        violations = det_violations + sem_violations

        if violations:
            total_penalty = sum(_SEVERITY_PENALTY[v.severity] for v in violations)
            score = round(max(0.0, 1.0 - min(1.0, total_penalty)), 4)
            confidence = round(
                sum((v.confidence if v.confidence is not None else 1.0) for v in violations)
                / len(violations),
                4,
            )
            eval_status = EvaluationStatus.VIOLATION
        elif semantic_status == SemanticEvaluationStatus.FAILED:
            eval_status = EvaluationStatus.PARTIAL
            score = 0.0
            confidence = 0.0
        else:
            eval_status = EvaluationStatus.PASSED
            score = 1.0
            confidence = 1.0

        persisted_idempotency_key = (
            f"{idempotency_key}:semerr:{evaluation_id.hex}"
            if semantic_status == SemanticEvaluationStatus.FAILED
            else idempotency_key
        )
        recorded_error = (
            f"SemanticEvaluationError[{semantic_error_category}]: {semantic_error_message}"
            if semantic_status == SemanticEvaluationStatus.FAILED
            else None
        )

        evaluation = EvaluationResult(
            id=evaluation_id,
            call_id=call_id,
            status=eval_status,
            score=score,
            confidence=confidence,
            engine_version=ENGINE_VERSION,
            policy_pack_version=policy_pack_version,
            evaluated_policy_count=len(active_policies),
            violation_count=len(violations),
            idempotency_key=persisted_idempotency_key,
            error=recorded_error,
            created_at=now,
            evaluation_mode=mode,
            deterministic_status=det_status,
            semantic_status=semantic_status,
            deterministic_violation_count=len(det_violations),
            semantic_violation_count=len(sem_violations),
            llm_provider=llm_provider_name if mode == EvaluationMode.COMBINED else None,
            llm_model=llm_model_name if mode == EvaluationMode.COMBINED else None,
            prompt_version=used_prompt_version,
            semantic_error_category=semantic_error_category,
        )

        try:
            persisted_eval, persisted_violations = self._eval_repo.save_evaluation_bundle(
                evaluation=evaluation,
                violations=violations,
            )
        except ConflictError:
            winner = self._eval_repo.get_by_idempotency_key(
                call_id=call_id,
                idempotency_key=persisted_idempotency_key,
            )
            if winner is not None:
                return winner[0], winner[1], True
            raise

        logger.info(
            "Call evaluation completed",
            extra={
                "event": "call.evaluation.completed",
                "call_id": str(call_id),
                "evaluation_id": str(persisted_eval.id),
                "status": persisted_eval.status.value,
                "evaluation_mode": persisted_eval.evaluation_mode.value,
                "deterministic_status": persisted_eval.deterministic_status.value,
                "semantic_status": persisted_eval.semantic_status.value,
                "engine_version": persisted_eval.engine_version,
                "policy_pack_version": persisted_eval.policy_pack_version,
                "evaluated_policy_count": persisted_eval.evaluated_policy_count,
                "violation_count": persisted_eval.violation_count,
                "deterministic_violation_count": persisted_eval.deterministic_violation_count,
                "semantic_violation_count": persisted_eval.semantic_violation_count,
            },
        )
        return persisted_eval, persisted_violations, False

    def _evaluate_deterministic(
        self,
        *,
        call_id: UUID,
        evaluation_id: UUID,
        turns: Sequence[ConversationTurn],
        active_policies: Sequence[PolicyDefinition],
        now: datetime,
    ) -> list[Violation]:
        turn_by_id = {turn.id: turn for turn in turns}
        seen_fingerprints: set[str] = set()
        violations: list[Violation] = []

        for policy in active_policies:
            if not policy.enabled:
                continue
            for rule_cfg in policy.rules:
                if not rule_cfg.enabled:
                    continue
                rule = build_rule(rule_cfg)
                if rule_cfg.scope == "conversation":
                    findings = rule.evaluate_conversation(turns)
                else:
                    findings = []
                    for turn in turns:
                        findings.extend(rule.evaluate_turn(turn))

                for finding in findings:
                    if finding.turn_id is not None:
                        source_turn = turn_by_id.get(finding.turn_id)
                        if source_turn is None:
                            raise RuntimeError("Finding referenced non-existent turn_id")
                        if finding.char_start is not None and finding.char_end is not None:
                            actual_slice = source_turn.content[
                                finding.char_start : finding.char_end
                            ]
                            if actual_slice != finding.evidence:
                                raise RuntimeError("Evidence integrity verification failed")

                    fingerprint = compute_violation_fingerprint(
                        call_id=call_id,
                        policy_id=policy.id,
                        policy_version=policy.version,
                        rule_id=finding.rule_id,
                        turn_id=finding.turn_id,
                        char_start=finding.char_start,
                        char_end=finding.char_end,
                        evidence=finding.evidence,
                        source=FindingSource.DETERMINISTIC.value,
                    )
                    if fingerprint in seen_fingerprints:
                        continue
                    seen_fingerprints.add(fingerprint)

                    violations.append(
                        Violation(
                            id=uuid4(),
                            call_id=call_id,
                            evaluation_id=evaluation_id,
                            policy_id=policy.id,
                            policy_version=policy.version,
                            rule_id=finding.rule_id,
                            turn_id=finding.turn_id,
                            char_start=finding.char_start,
                            char_end=finding.char_end,
                            severity=policy.severity,
                            evidence=finding.evidence,
                            fingerprint=fingerprint,
                            timestamp=now,
                            source=FindingSource.DETERMINISTIC,
                        )
                    )
        return violations

    def _evaluate_semantic(
        self,
        *,
        call_id: UUID,
        turns: Sequence[ConversationTurn],
        active_policies: Sequence[PolicyDefinition],
    ) -> list[ValidatedSemanticFinding]:
        if self._llm_provider is None:
            raise SemanticEvaluationError(
                "LLM judge provider is not configured for combined evaluation",
                error_category="provider_unconfigured",
            )
        raw_result = self._llm_provider.evaluate(
            call_id=call_id,
            turns=turns,
            policies=active_policies,
            prompt_version=self._prompt_version,
        )
        return validate_semantic_findings(
            raw_findings=raw_result.parsed.findings,
            turns=turns,
            policies=active_policies,
        )

    def list_call_evaluations(
        self,
        call_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[EvaluationResult], int]:
        """List evaluation results for an existing call."""
        if self._call_repo.get_by_id(call_id) is None:
            raise EntityNotFoundError(
                f"Call {call_id} not found", details={"call_id": str(call_id)}
            )
        return self._eval_repo.list_evaluations_by_call(call_id, offset=offset, limit=limit)

    def list_call_violations(
        self,
        call_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
        severity: Severity | None = None,
        policy_id: UUID | None = None,
    ) -> tuple[list[Violation], int]:
        """List detected violations for an existing call."""
        if self._call_repo.get_by_id(call_id) is None:
            raise EntityNotFoundError(
                f"Call {call_id} not found", details={"call_id": str(call_id)}
            )
        return self._eval_repo.list_violations_by_call(
            call_id,
            offset=offset,
            limit=limit,
            severity=severity,
            policy_id=policy_id,
        )

    def get_violation(self, violation_id: UUID) -> Violation:
        """Fetch a single Violation by UUID."""
        violation = self._eval_repo.get_violation_by_id(violation_id)
        if violation is None:
            raise EntityNotFoundError(
                f"Violation {violation_id} not found",
                details={"violation_id": str(violation_id)},
            )
        return violation
