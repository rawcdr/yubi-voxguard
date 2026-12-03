"""Pure domain layer containing VoxGuard entities, enums, and invariants."""

from voxguard.domain.enums import (
    AUDIT_JOB_TRANSITIONS,
    AudioFormat,
    AuditJobStatus,
    CallStatus,
    EvaluationStatus,
    Severity,
    SpeakerRole,
    validate_audit_job_transition,
)
from voxguard.domain.models import (
    AuditJob,
    Call,
    Conversation,
    ConversationTurn,
    EvaluationResult,
    Policy,
    Violation,
    ensure_utc,
)
from voxguard.domain.transcription import (
    AudioInspection,
    TranscriptionMetadata,
    TranscriptionResult,
    TranscriptSegment,
)

__all__ = [
    "AUDIT_JOB_TRANSITIONS",
    "AudioFormat",
    "AudioInspection",
    "AuditJob",
    "AuditJobStatus",
    "Call",
    "CallStatus",
    "Conversation",
    "ConversationTurn",
    "EvaluationResult",
    "EvaluationStatus",
    "Policy",
    "Severity",
    "SpeakerRole",
    "TranscriptSegment",
    "TranscriptionMetadata",
    "TranscriptionResult",
    "Violation",
    "ensure_utc",
    "validate_audit_job_transition",
]
