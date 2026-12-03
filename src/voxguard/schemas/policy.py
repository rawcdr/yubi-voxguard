"""Pydantic schemas for policies, violations, and safety evaluation results."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from voxguard.domain.enums import (
    EvaluationMode,
    EvaluationStatus,
    FindingSource,
    PolicyCategory,
    RuleType,
    SemanticEvaluationStatus,
    Severity,
    SpeakerRole,
)
from voxguard.domain.models import EvaluationResult, Violation
from voxguard.domain.policy import PolicyDefinition, RuleConfig


class MultiTurnStepSchema(BaseModel):
    """API schema describing a multi-turn rule step."""

    speaker: SpeakerRole | None = None
    patterns: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    must_not_contain: list[str] = Field(default_factory=list)
    max_turn_gap: int = 3


class RuleConfigSchema(BaseModel):
    """API representation of a declarative deterministic rule configuration."""

    rule_id: str
    rule_type: RuleType
    description: str
    enabled: bool = True
    scope: str = "turn"
    speakers: list[SpeakerRole] = Field(default_factory=list)
    case_sensitive: bool = False
    patterns: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    context_keywords: list[str] = Field(default_factory=list)
    excluded_context_keywords: list[str] = Field(default_factory=list)
    steps: list[MultiTurnStepSchema] = Field(default_factory=list)

    @classmethod
    def from_domain(cls, rule: RuleConfig) -> "RuleConfigSchema":
        """Build RuleConfigSchema from domain RuleConfig."""
        return cls(
            rule_id=rule.rule_id,
            rule_type=rule.rule_type,
            description=rule.description,
            enabled=rule.enabled,
            scope=rule.scope,
            speakers=list(rule.speakers),
            case_sensitive=rule.case_sensitive,
            patterns=list(rule.patterns),
            keywords=list(rule.keywords),
            context_keywords=list(rule.context_keywords),
            excluded_context_keywords=list(rule.excluded_context_keywords),
            steps=[MultiTurnStepSchema(**step.to_dict()) for step in rule.steps],
        )


class PolicyResponse(BaseModel):
    """API representation of a versioned Policy."""

    id: UUID
    name: str
    description: str
    category: PolicyCategory
    severity: Severity
    enabled: bool
    version: int
    rules: list[RuleConfigSchema]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, policy: PolicyDefinition) -> "PolicyResponse":
        """Build PolicyResponse from domain PolicyDefinition."""
        return cls(
            id=policy.id,
            name=policy.name,
            description=policy.description,
            category=policy.category,
            severity=policy.severity,
            enabled=policy.enabled,
            version=policy.version,
            rules=[RuleConfigSchema.from_domain(rule) for rule in policy.rules],
            created_at=policy.created_at.astimezone(UTC),
            updated_at=policy.updated_at.astimezone(UTC),
        )


class PaginatedPoliciesResponse(BaseModel):
    """Paginated list of policies."""

    items: list[PolicyResponse]
    total: int
    limit: int
    offset: int


class EvaluateCallRequest(BaseModel):
    """Optional request payload for POST /api/v1/calls/{call_id}/evaluate."""

    policy_ids: list[UUID] | None = Field(default=None)
    mode: EvaluationMode = Field(default=EvaluationMode.DETERMINISTIC_ONLY)


class ViolationResponse(BaseModel):
    """API representation of a single detected safety violation."""

    id: UUID
    call_id: UUID
    evaluation_id: UUID | None = None
    policy_id: UUID
    policy_version: int
    rule_id: str
    severity: Severity
    evidence: str
    turn_id: UUID | None = None
    char_start: int | None = None
    char_end: int | None = None
    fingerprint: str
    timestamp: datetime
    source: FindingSource = FindingSource.DETERMINISTIC
    reasoning_summary: str | None = None
    confidence: float | None = Field(
        default=None,
        description="Heuristic judge confidence signal in [0.0, 1.0], not calibrated probability.",
    )
    recommended_action: str | None = None

    @classmethod
    def from_domain(cls, violation: Violation) -> "ViolationResponse":
        """Build ViolationResponse from domain Violation."""
        return cls(
            id=violation.id,
            call_id=violation.call_id,
            evaluation_id=violation.evaluation_id,
            policy_id=violation.policy_id,
            policy_version=violation.policy_version,
            rule_id=violation.rule_id,
            severity=violation.severity,
            evidence=violation.evidence,
            turn_id=violation.turn_id,
            char_start=violation.char_start,
            char_end=violation.char_end,
            fingerprint=violation.fingerprint,
            timestamp=violation.timestamp.astimezone(UTC),
            source=violation.source,
            reasoning_summary=violation.reasoning_summary,
            confidence=violation.confidence,
            recommended_action=violation.recommended_action,
        )


class EvaluationResultResponse(BaseModel):
    """API representation of an EvaluationResult."""

    id: UUID
    call_id: UUID
    status: EvaluationStatus
    score: float
    confidence: float
    engine_version: str
    policy_pack_version: str
    evaluated_policy_count: int
    violation_count: int
    error: str | None = None
    created_at: datetime
    evaluation_mode: EvaluationMode = EvaluationMode.DETERMINISTIC_ONLY
    deterministic_status: EvaluationStatus = EvaluationStatus.PASSED
    semantic_status: SemanticEvaluationStatus = SemanticEvaluationStatus.SKIPPED
    deterministic_violation_count: int = 0
    semantic_violation_count: int = 0
    llm_provider: str | None = None
    llm_model: str | None = None
    prompt_version: str | None = None
    semantic_error_category: str | None = None

    @classmethod
    def from_domain(cls, evaluation: EvaluationResult) -> "EvaluationResultResponse":
        """Build EvaluationResultResponse from domain EvaluationResult."""
        return cls(
            id=evaluation.id,
            call_id=evaluation.call_id,
            status=evaluation.status,
            score=evaluation.score,
            confidence=evaluation.confidence,
            engine_version=evaluation.engine_version,
            policy_pack_version=evaluation.policy_pack_version,
            evaluated_policy_count=evaluation.evaluated_policy_count,
            violation_count=evaluation.violation_count,
            error=evaluation.error,
            created_at=evaluation.created_at.astimezone(UTC),
            evaluation_mode=evaluation.evaluation_mode,
            deterministic_status=evaluation.deterministic_status,
            semantic_status=evaluation.semantic_status,
            deterministic_violation_count=evaluation.deterministic_violation_count,
            semantic_violation_count=evaluation.semantic_violation_count,
            llm_provider=evaluation.llm_provider,
            llm_model=evaluation.llm_model,
            prompt_version=evaluation.prompt_version,
            semantic_error_category=evaluation.semantic_error_category,
        )


class DeterministicSummaryResponse(BaseModel):
    """Separate deterministic layer summary within an evaluation response."""

    status: EvaluationStatus
    violation_count: int


class SemanticSummaryResponse(BaseModel):
    """Separate LLM semantic layer summary within an evaluation response."""

    status: SemanticEvaluationStatus
    violation_count: int
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    error_category: str | None = None


class CallEvaluationResponse(BaseModel):
    """Response payload for POST /api/v1/calls/{call_id}/evaluate."""

    evaluation: EvaluationResultResponse
    violations: list[ViolationResponse]
    idempotent_replay: bool
    deterministic: DeterministicSummaryResponse
    semantic: SemanticSummaryResponse
    metadata: dict[str, Any] = Field(default_factory=dict)


class PaginatedViolationsResponse(BaseModel):
    """Paginated list of violation findings."""

    items: list[ViolationResponse]
    total: int
    limit: int
    offset: int


class PaginatedEvaluationsResponse(BaseModel):
    """Paginated list of call evaluation results."""

    items: list[EvaluationResultResponse]
    total: int
    limit: int
    offset: int
