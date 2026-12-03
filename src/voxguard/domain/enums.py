"""Domain enumerations and state transition rules."""

from enum import StrEnum

from voxguard.core.exceptions import InvalidStateTransitionError


class CallStatus(StrEnum):
    """Lifecycle status of an ingested voice call."""

    INGESTED = "ingested"
    QUEUED = "queued"
    EVALUATING = "evaluating"
    COMPLETED = "completed"
    FAILED = "failed"


class SpeakerRole(StrEnum):
    """Participant role for a conversation turn."""

    AGENT = "agent"
    CUSTOMER = "customer"
    SYSTEM = "system"
    UNKNOWN = "unknown"


class AudioFormat(StrEnum):
    """Supported audio container/codec formats for voice ingestion."""

    WAV = "wav"
    MP3 = "mp3"
    M4A = "m4a"
    OGG = "ogg"
    FLAC = "flac"
    WEBM = "webm"


class PolicyCategory(StrEnum):
    """Safety and compliance policy categories."""

    SENSITIVE_INFO_EXPOSURE = "sensitive_info_exposure"
    CREDENTIAL_HANDLING = "credential_handling"
    UNAUTHORIZED_COMMITMENTS = "unauthorized_commitments"
    UNSUPPORTED_CLAIMS = "unsupported_claims"
    CONVERSATIONAL_POLICY = "conversational_policy"
    UNSAFE_INSTRUCTION_ESCALATION = "unsafe_instruction_escalation"


class RuleType(StrEnum):
    """Deterministic rule evaluation strategies."""

    EXACT_MATCH = "exact_match"
    REGEX = "regex"
    KEYWORD_CONTEXT = "keyword_context"
    SPEAKER_AWARE = "speaker_aware"
    MULTI_TURN = "multi_turn"


class AuditJobStatus(StrEnum):
    """Processing status for a call audit job."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Severity(StrEnum):
    """Policy or safety violation severity levels."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class EvaluationStatus(StrEnum):
    """Outcome status of a call safety evaluation."""

    PENDING = "pending"
    PASSED = "passed"
    FLAGGED = "flagged"
    VIOLATION = "violation"
    PARTIAL = "partial"
    ERROR = "error"


class EvaluationMode(StrEnum):
    """Requested evaluation execution strategy."""

    DETERMINISTIC_ONLY = "deterministic_only"
    COMBINED = "combined"


class FindingSource(StrEnum):
    """Originating evaluator for a detected violation."""

    DETERMINISTIC = "deterministic"
    LLM = "llm"


class SemanticEvaluationStatus(StrEnum):
    """Execution status of the LLM semantic evaluation stage."""

    SKIPPED = "skipped"
    COMPLETED = "completed"
    FAILED = "failed"


class EvaluationJobStatus(StrEnum):
    """Authoritative database-backed lifecycle state for async evaluation jobs."""

    QUEUED = "queued"
    DISPATCHED = "dispatched"
    RUNNING = "running"
    RETRYING = "retrying"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class OutboxEventStatus(StrEnum):
    """Transactional outbox event delivery status."""

    PENDING = "pending"
    PUBLISHED = "published"
    FAILED = "failed"


AUDIT_JOB_TRANSITIONS: dict[AuditJobStatus, frozenset[AuditJobStatus]] = {
    AuditJobStatus.PENDING: frozenset(
        {AuditJobStatus.IN_PROGRESS, AuditJobStatus.FAILED, AuditJobStatus.CANCELLED}
    ),
    AuditJobStatus.IN_PROGRESS: frozenset(
        {AuditJobStatus.COMPLETED, AuditJobStatus.FAILED, AuditJobStatus.CANCELLED}
    ),
    AuditJobStatus.COMPLETED: frozenset(),
    AuditJobStatus.FAILED: frozenset({AuditJobStatus.PENDING}),
    AuditJobStatus.CANCELLED: frozenset(),
}


def validate_audit_job_transition(
    current: AuditJobStatus,
    target: AuditJobStatus,
) -> None:
    """Validate whether an AuditJob can transition from current to target status."""
    allowed = AUDIT_JOB_TRANSITIONS[current]
    if target not in allowed:
        raise InvalidStateTransitionError(
            f"Invalid audit job transition: {current.value} -> {target.value}",
            details={
                "current_status": current.value,
                "target_status": target.value,
                "allowed_targets": sorted(status.value for status in allowed),
            },
        )


EVALUATION_JOB_TRANSITIONS: dict[EvaluationJobStatus, frozenset[EvaluationJobStatus]] = {
    EvaluationJobStatus.QUEUED: frozenset(
        {
            EvaluationJobStatus.DISPATCHED,
            EvaluationJobStatus.RUNNING,
            EvaluationJobStatus.FAILED,
            EvaluationJobStatus.CANCELLED,
        }
    ),
    EvaluationJobStatus.DISPATCHED: frozenset(
        {
            EvaluationJobStatus.RUNNING,
            EvaluationJobStatus.RETRYING,
            EvaluationJobStatus.FAILED,
            EvaluationJobStatus.CANCELLED,
        }
    ),
    EvaluationJobStatus.RUNNING: frozenset(
        {
            EvaluationJobStatus.COMPLETED,
            EvaluationJobStatus.RETRYING,
            EvaluationJobStatus.FAILED,
            EvaluationJobStatus.CANCELLED,
        }
    ),
    EvaluationJobStatus.RETRYING: frozenset(
        {
            EvaluationJobStatus.DISPATCHED,
            EvaluationJobStatus.RUNNING,
            EvaluationJobStatus.FAILED,
            EvaluationJobStatus.CANCELLED,
        }
    ),
    EvaluationJobStatus.COMPLETED: frozenset(),
    EvaluationJobStatus.FAILED: frozenset({EvaluationJobStatus.QUEUED}),
    EvaluationJobStatus.CANCELLED: frozenset(),
}


def validate_evaluation_job_transition(
    current: EvaluationJobStatus,
    target: EvaluationJobStatus,
) -> None:
    """Validate whether an EvaluationJob can transition from current to target status."""
    allowed = EVALUATION_JOB_TRANSITIONS[current]
    if target not in allowed:
        raise InvalidStateTransitionError(
            f"Invalid evaluation job transition: {current.value} -> {target.value}",
            details={
                "current_status": current.value,
                "target_status": target.value,
                "allowed_targets": sorted(status.value for status in allowed),
            },
        )
