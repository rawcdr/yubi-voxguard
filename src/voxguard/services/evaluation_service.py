"""Deterministic safety evaluation pipeline orchestrating policies, rules, and persistence."""

import hashlib
import json
import logging
from collections.abc import Sequence
from uuid import UUID, uuid4

from voxguard.core.exceptions import (
    ConflictError,
    DatabaseOperationError,
    EntityNotFoundError,
)
from voxguard.domain.enums import EvaluationStatus, Severity
from voxguard.domain.models import ConversationTurn, EvaluationResult, Violation, utc_now
from voxguard.domain.policy import (
    ENGINE_VERSION,
    PolicyDefinition,
    compute_violation_fingerprint,
)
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
            "rules": [r.rule_id for r in p.rules if r.enabled],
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
    raw = json.dumps(
        {
            "call_id": str(call_id),
            "engine_version": ENGINE_VERSION,
            "policy_pack_version": policy_pack_version,
            "turns": turn_snapshot,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class EvaluationService:
    """Executes deterministic policy packs against calls and persists audit findings."""

    def __init__(
        self,
        *,
        call_repository: CallRepository,
        policy_repository: PolicyRepository,
        evaluation_repository: EvaluationRepository,
    ) -> None:
        self._call_repo = call_repository
        self._policy_repo = policy_repository
        self._eval_repo = evaluation_repository

    def ensure_policies_seeded(self) -> None:
        """Ensure the default demonstration policy pack is present in the registry."""
        self._policy_repo.seed_defaults(load_default_policy_pack())

    def evaluate_call(
        self,
        call_id: UUID,
        *,
        policy_ids: Sequence[UUID] | None = None,
    ) -> tuple[EvaluationResult, list[Violation], bool]:
        """Run deterministic policy evaluation on a call.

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
        idempotency_key = _compute_evaluation_idempotency_key(
            call_id=call_id,
            turns=turns,
            policy_pack_version=policy_pack_version,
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
                    "policy_pack_version": policy_pack_version,
                    "violation_count": len(existing_violations),
                },
            )
            return existing_eval, existing_violations, True

        now = utc_now()
        evaluation_id = uuid4()
        turn_by_id = {turn.id: turn for turn in turns}
        seen_fingerprints: set[str] = set()
        violations: list[Violation] = []

        try:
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
                            )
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
            )
            try:
                self._eval_repo.save_evaluation_bundle(evaluation=error_eval, violations=())
            except Exception:
                logger.exception("Failed to persist error evaluation record")
            raise DatabaseOperationError(
                "Safety evaluation failed; safety was not assumed",
                details={"call_id": str(call_id), "error_type": type(exc).__name__},
            ) from exc

        if not violations:
            eval_status = EvaluationStatus.PASSED
            score = 1.0
        else:
            total_penalty = sum(_SEVERITY_PENALTY[v.severity] for v in violations)
            score = round(max(0.0, 1.0 - min(1.0, total_penalty)), 4)
            eval_status = EvaluationStatus.VIOLATION

        evaluation = EvaluationResult(
            id=evaluation_id,
            call_id=call_id,
            status=eval_status,
            score=score,
            confidence=1.0,
            engine_version=ENGINE_VERSION,
            policy_pack_version=policy_pack_version,
            evaluated_policy_count=len(active_policies),
            violation_count=len(violations),
            idempotency_key=idempotency_key,
            error=None,
            created_at=now,
        )

        try:
            persisted_eval, persisted_violations = self._eval_repo.save_evaluation_bundle(
                evaluation=evaluation,
                violations=violations,
            )
        except ConflictError:
            winner = self._eval_repo.get_by_idempotency_key(
                call_id=call_id,
                idempotency_key=idempotency_key,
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
                "engine_version": persisted_eval.engine_version,
                "policy_pack_version": persisted_eval.policy_pack_version,
                "evaluated_policy_count": persisted_eval.evaluated_policy_count,
                "violation_count": persisted_eval.violation_count,
            },
        )
        return persisted_eval, persisted_violations, False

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
