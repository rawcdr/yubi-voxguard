"""Strict validator for LLM semantic findings against transcript and policy registry."""

from collections.abc import Sequence
from uuid import UUID

from voxguard.core.exceptions import SemanticEvaluationError
from voxguard.domain.models import ConversationTurn
from voxguard.domain.policy import PolicyDefinition
from voxguard.llm.schemas import LLMSemanticFindingRaw, ValidatedSemanticFinding


def validate_semantic_findings(
    *,
    raw_findings: Sequence[LLMSemanticFindingRaw],
    turns: Sequence[ConversationTurn],
    policies: Sequence[PolicyDefinition],
) -> list[ValidatedSemanticFinding]:
    """Validate policy existence, severity parity, and exact character-offset evidence."""
    turns_by_id: dict[UUID, ConversationTurn] = {turn.id: turn for turn in turns}
    policies_by_key: dict[tuple[UUID, int], PolicyDefinition] = {
        (policy.id, policy.version): policy for policy in policies if policy.enabled
    }

    validated: list[ValidatedSemanticFinding] = []
    for raw in raw_findings:
        policy = policies_by_key.get((raw.policy_id, raw.policy_version))
        if policy is None:
            raise SemanticEvaluationError(
                f"LLM returned unknown or inactive policy ({raw.policy_id}, v{raw.policy_version})",
                error_category="unknown_policy",
                details={
                    "policy_id": str(raw.policy_id),
                    "policy_version": raw.policy_version,
                },
            )

        if raw.severity != policy.severity:
            raise SemanticEvaluationError(
                f"LLM severity '{raw.severity.value}' does not match policy severity "
                f"'{policy.severity.value}'",
                error_category="invalid_severity",
                details={
                    "policy_id": str(raw.policy_id),
                    "expected_severity": policy.severity.value,
                    "actual_severity": raw.severity.value,
                },
            )

        turn = turns_by_id.get(raw.turn_id)
        if turn is None:
            raise SemanticEvaluationError(
                f"LLM referenced unknown turn_id {raw.turn_id}",
                error_category="invalid_evidence_offsets",
                details={"turn_id": str(raw.turn_id)},
            )

        if raw.char_start < 0 or raw.char_end <= raw.char_start or raw.char_end > len(turn.content):
            raise SemanticEvaluationError(
                "LLM returned out-of-bounds character offsets",
                error_category="invalid_evidence_offsets",
                details={
                    "turn_id": str(raw.turn_id),
                    "char_start": raw.char_start,
                    "char_end": raw.char_end,
                    "turn_length": len(turn.content),
                },
            )

        actual_slice = turn.content[raw.char_start : raw.char_end]
        if actual_slice != raw.evidence:
            raise SemanticEvaluationError(
                "LLM evidence does not exactly match turn.content[char_start:char_end]",
                error_category="invalid_evidence_offsets",
                details={"turn_id": str(raw.turn_id)},
            )

        validated.append(
            ValidatedSemanticFinding(
                policy_id=policy.id,
                policy_version=policy.version,
                severity=policy.severity,
                rule_id=raw.rule_id.strip(),
                turn_id=turn.id,
                evidence=actual_slice,
                char_start=raw.char_start,
                char_end=raw.char_end,
                reasoning_summary=raw.reasoning_summary.strip(),
                confidence=raw.confidence,
                recommended_action=raw.recommended_action.strip(),
            )
        )

    return validated
