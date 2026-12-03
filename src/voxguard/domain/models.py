"""Pure Python domain entities and invariant enforcement."""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from voxguard.core.exceptions import DomainValidationError
from voxguard.domain.enums import (
    AuditJobStatus,
    CallStatus,
    EvaluationJobStatus,
    EvaluationMode,
    EvaluationStatus,
    FindingSource,
    OutboxEventStatus,
    PolicyCategory,
    SemanticEvaluationStatus,
    Severity,
    SpeakerRole,
    validate_audit_job_transition,
    validate_evaluation_job_transition,
)


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(UTC)


def ensure_utc(value: datetime, field_name: str) -> datetime:
    """Validate timezone awareness and normalize a datetime to UTC."""
    if not isinstance(value, datetime):
        raise DomainValidationError(f"{field_name} must be a valid datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise DomainValidationError(f"{field_name} must include timezone information")
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class ConversationTurn:
    """Immutable single speaker turn inside a voice call conversation."""

    id: UUID
    call_id: UUID
    sequence_number: int
    speaker: SpeakerRole
    content: str
    timestamp: datetime
    start_seconds: float | None = None
    end_seconds: float | None = None
    speaker_label: str | None = None
    confidence: float | None = None

    def __post_init__(self) -> None:
        if self.sequence_number < 0:
            raise DomainValidationError(
                "Turn sequence_number must be non-negative",
                details={"sequence_number": self.sequence_number},
            )
        if not isinstance(self.speaker, SpeakerRole):
            object.__setattr__(self, "speaker", SpeakerRole(self.speaker))
        # Preserve original transcript text verbatim; only validate non-blank content.
        if not self.content or not self.content.strip():
            raise DomainValidationError(
                "Turn content must not be empty or whitespace-only",
                details={"sequence_number": self.sequence_number},
            )
        if self.start_seconds is not None and self.start_seconds < 0.0:
            raise DomainValidationError("Turn start_seconds must be non-negative")
        if self.end_seconds is not None:
            if self.end_seconds < 0.0:
                raise DomainValidationError("Turn end_seconds must be non-negative")
            if self.start_seconds is not None and self.end_seconds < self.start_seconds:
                raise DomainValidationError("Turn end_seconds cannot be less than start_seconds")
        if self.confidence is not None and not 0.0 <= self.confidence <= 1.0:
            raise DomainValidationError("Turn confidence must be between 0.0 and 1.0")
        object.__setattr__(self, "timestamp", ensure_utc(self.timestamp, "turn.timestamp"))


@dataclass(frozen=True, slots=True)
class Conversation:
    """Ordered collection of turns belonging to a single call."""

    id: UUID
    call_id: UUID
    turns: tuple[ConversationTurn, ...]
    created_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "created_at",
            ensure_utc(self.created_at, "conversation.created_at"),
        )
        seen_sequences: set[int] = set()
        prev_sequence: int | None = None
        prev_timestamp: datetime | None = None

        for idx, turn in enumerate(self.turns):
            if turn.call_id != self.call_id:
                raise DomainValidationError(
                    "Conversation turn does not belong to parent call",
                    details={"turn_call_id": str(turn.call_id), "call_id": str(self.call_id)},
                )
            if turn.sequence_number in seen_sequences:
                raise DomainValidationError(
                    f"Duplicate turn sequence_number: {turn.sequence_number}",
                    details={"sequence_number": turn.sequence_number},
                )
            seen_sequences.add(turn.sequence_number)

            if idx == 0:
                if turn.sequence_number not in (0, 1):
                    raise DomainValidationError(
                        "First turn sequence_number must start at 0 or 1",
                        details={"sequence_number": turn.sequence_number},
                    )
            elif prev_sequence is not None and turn.sequence_number != prev_sequence + 1:
                raise DomainValidationError(
                    "Turn sequence_number values must be strictly consecutive in ascending order",
                    details={
                        "previous_sequence": prev_sequence,
                        "sequence_number": turn.sequence_number,
                    },
                )

            if prev_timestamp is not None and turn.timestamp < prev_timestamp:
                raise DomainValidationError(
                    "Turn timestamps must be monotonically non-decreasing",
                    details={
                        "sequence_number": turn.sequence_number,
                        "previous_timestamp": prev_timestamp.isoformat(),
                        "timestamp": turn.timestamp.isoformat(),
                    },
                )

            prev_sequence = turn.sequence_number
            prev_timestamp = turn.timestamp

    @property
    def turn_count(self) -> int:
        """Return total number of turns in the conversation."""
        return len(self.turns)


@dataclass(slots=True)
class Call:
    """Voice call aggregate root representing metadata and optional transcript."""

    external_call_id: str
    started_at: datetime
    id: UUID = field(default_factory=uuid4)
    status: CallStatus = CallStatus.INGESTED
    ended_at: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    conversation: Conversation | None = None
    idempotency_hash: str | None = None
    turn_count: int = 0
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        normalized_ext_id = self.external_call_id.strip()
        if not normalized_ext_id:
            raise DomainValidationError("external_call_id must not be empty")
        self.external_call_id = normalized_ext_id

        if not isinstance(self.status, CallStatus):
            self.status = CallStatus(self.status)

        self.started_at = ensure_utc(self.started_at, "call.started_at")
        if self.ended_at is not None:
            self.ended_at = ensure_utc(self.ended_at, "call.ended_at")
            if self.ended_at < self.started_at:
                raise DomainValidationError(
                    "call.ended_at cannot be earlier than call.started_at",
                    details={
                        "started_at": self.started_at.isoformat(),
                        "ended_at": self.ended_at.isoformat(),
                    },
                )

        self.created_at = ensure_utc(self.created_at, "call.created_at")
        self.updated_at = ensure_utc(self.updated_at, "call.updated_at")

        if self.conversation is not None:
            if self.conversation.call_id != self.id:
                raise DomainValidationError("Conversation call_id must match Call.id")
            self.turn_count = self.conversation.turn_count


@dataclass(slots=True)
class AuditJob:
    """Asynchronous/trackable audit workflow job for a call."""

    call_id: UUID
    id: UUID = field(default_factory=uuid4)
    status: AuditJobStatus = AuditJobStatus.PENDING
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    error: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, AuditJobStatus):
            self.status = AuditJobStatus(self.status)
        self.created_at = ensure_utc(self.created_at, "audit_job.created_at")
        self.updated_at = ensure_utc(self.updated_at, "audit_job.updated_at")

    def transition_to(
        self,
        new_status: AuditJobStatus,
        error: str | None = None,
        at: datetime | None = None,
    ) -> "AuditJob":
        """Transition audit job status after validating lifecycle rules."""
        validate_audit_job_transition(self.status, new_status)
        transition_time = ensure_utc(at, "audit_job.updated_at") if at is not None else utc_now()
        next_error = error if new_status == AuditJobStatus.FAILED else None
        return replace(
            self,
            status=new_status,
            error=next_error,
            updated_at=transition_time,
        )


@dataclass(frozen=True, slots=True)
class Policy:
    """Safety or invariant rule definition evaluated against calls."""

    name: str
    description: str
    severity: Severity
    id: UUID = field(default_factory=uuid4)
    category: PolicyCategory = PolicyCategory.CONVERSATIONAL_POLICY
    enabled: bool = True
    version: int = 1
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise DomainValidationError("Policy name must not be empty")
        if self.version < 1:
            raise DomainValidationError("Policy version must be >= 1")
        if not isinstance(self.severity, Severity):
            object.__setattr__(self, "severity", Severity(self.severity))
        if not isinstance(self.category, PolicyCategory):
            object.__setattr__(self, "category", PolicyCategory(self.category))
        object.__setattr__(self, "created_at", ensure_utc(self.created_at, "policy.created_at"))
        object.__setattr__(self, "updated_at", ensure_utc(self.updated_at, "policy.updated_at"))


@dataclass(frozen=True, slots=True)
class Violation:
    """Detected policy breach associated with a specific call, policy, and evidence span."""

    call_id: UUID
    policy_id: UUID
    severity: Severity
    evidence: str
    id: UUID = field(default_factory=uuid4)
    evaluation_id: UUID | None = None
    policy_version: int = 1
    rule_id: str = "unspecified"
    source: FindingSource = FindingSource.DETERMINISTIC
    turn_id: UUID | None = None
    char_start: int | None = None
    char_end: int | None = None
    reasoning_summary: str | None = None
    # Heuristic severity/judge confidence signal in [0.0, 1.0], NOT a calibrated probability.
    confidence: float | None = None
    recommended_action: str | None = None
    fingerprint: str = ""
    timestamp: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        if not self.evidence or not self.evidence.strip():
            raise DomainValidationError("Violation evidence must not be empty")
        if self.policy_version < 1:
            raise DomainValidationError("Violation policy_version must be >= 1")
        if not self.rule_id.strip():
            raise DomainValidationError("Violation rule_id must not be empty")
        if not isinstance(self.source, FindingSource):
            object.__setattr__(self, "source", FindingSource(self.source))
        if (self.char_start is None) != (self.char_end is None):
            raise DomainValidationError("char_start and char_end must both be set or both None")
        if (
            self.char_start is not None
            and self.char_end is not None
            and (self.char_start < 0 or self.char_end < self.char_start)
        ):
            raise DomainValidationError("Invalid character offsets on Violation")
        if self.confidence is not None and not 0.0 <= self.confidence <= 1.0:
            raise DomainValidationError("Violation confidence must be between 0.0 and 1.0")
        if not isinstance(self.severity, Severity):
            object.__setattr__(self, "severity", Severity(self.severity))
        object.__setattr__(self, "timestamp", ensure_utc(self.timestamp, "violation.timestamp"))


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """Aggregate safety verification outcome for a call.

    Note: ``confidence`` is a bounded heuristic aggregation signal in [0.0, 1.0],
    not a calibrated probability distribution.
    """

    call_id: UUID
    status: EvaluationStatus
    score: float
    confidence: float
    id: UUID = field(default_factory=uuid4)
    engine_version: str = "phase3-deterministic-v1"
    policy_pack_version: str = ""
    evaluated_policy_count: int = 0
    violation_count: int = 0
    evaluation_mode: EvaluationMode = EvaluationMode.DETERMINISTIC_ONLY
    deterministic_status: EvaluationStatus = EvaluationStatus.PASSED
    semantic_status: SemanticEvaluationStatus = SemanticEvaluationStatus.SKIPPED
    deterministic_violation_count: int = 0
    semantic_violation_count: int = 0
    llm_provider: str | None = None
    llm_model: str | None = None
    prompt_version: str | None = None
    semantic_error_category: str | None = None
    idempotency_key: str = ""
    error: str | None = None
    created_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        if not isinstance(self.status, EvaluationStatus):
            object.__setattr__(self, "status", EvaluationStatus(self.status))
        if not isinstance(self.evaluation_mode, EvaluationMode):
            object.__setattr__(self, "evaluation_mode", EvaluationMode(self.evaluation_mode))
        if not isinstance(self.deterministic_status, EvaluationStatus):
            object.__setattr__(
                self, "deterministic_status", EvaluationStatus(self.deterministic_status)
            )
        if not isinstance(self.semantic_status, SemanticEvaluationStatus):
            object.__setattr__(
                self, "semantic_status", SemanticEvaluationStatus(self.semantic_status)
            )
        if not 0.0 <= self.score <= 1.0:
            raise DomainValidationError("EvaluationResult score must be between 0.0 and 1.0")
        if not 0.0 <= self.confidence <= 1.0:
            raise DomainValidationError("EvaluationResult confidence must be between 0.0 and 1.0")
        if (
            self.evaluated_policy_count < 0
            or self.violation_count < 0
            or self.deterministic_violation_count < 0
            or self.semantic_violation_count < 0
        ):
            raise DomainValidationError("Evaluation counts must be non-negative")
        object.__setattr__(
            self,
            "created_at",
            ensure_utc(self.created_at, "evaluation_result.created_at"),
        )


@dataclass(frozen=True, slots=True)
class EvaluationJob:
    """Authoritative database-backed asynchronous evaluation job."""

    call_id: UUID
    id: UUID = field(default_factory=uuid4)
    evaluation_mode: EvaluationMode = EvaluationMode.COMBINED
    policy_ids: tuple[UUID, ...] | None = None
    status: EvaluationJobStatus = EvaluationJobStatus.QUEUED
    attempt_count: int = 0
    max_attempts: int = 3
    evaluation_id: UUID | None = None
    error_category: str | None = None
    error_message: str | None = None
    correlation_id: str | None = None
    worker_id: str | None = None
    lease_expires_at: datetime | None = None
    next_retry_at: datetime | None = None
    idempotency_key: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    started_at: datetime | None = None
    updated_at: datetime = field(default_factory=utc_now)
    completed_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.evaluation_mode, EvaluationMode):
            object.__setattr__(self, "evaluation_mode", EvaluationMode(self.evaluation_mode))
        if not isinstance(self.status, EvaluationJobStatus):
            object.__setattr__(self, "status", EvaluationJobStatus(self.status))
        if self.attempt_count < 0 or self.max_attempts < 1:
            raise DomainValidationError("Invalid attempt_count or max_attempts on EvaluationJob")
        object.__setattr__(
            self, "created_at", ensure_utc(self.created_at, "evaluation_job.created_at")
        )
        object.__setattr__(
            self, "updated_at", ensure_utc(self.updated_at, "evaluation_job.updated_at")
        )
        if self.started_at is not None:
            object.__setattr__(
                self, "started_at", ensure_utc(self.started_at, "evaluation_job.started_at")
            )
        if self.completed_at is not None:
            object.__setattr__(
                self, "completed_at", ensure_utc(self.completed_at, "evaluation_job.completed_at")
            )
        if self.lease_expires_at is not None:
            object.__setattr__(
                self,
                "lease_expires_at",
                ensure_utc(self.lease_expires_at, "evaluation_job.lease_expires_at"),
            )
        if self.next_retry_at is not None:
            object.__setattr__(
                self,
                "next_retry_at",
                ensure_utc(self.next_retry_at, "evaluation_job.next_retry_at"),
            )

    def transition_to(
        self,
        new_status: EvaluationJobStatus,
        *,
        error_category: str | None = None,
        error_message: str | None = None,
        worker_id: str | None = None,
        evaluation_id: UUID | None = None,
        lease_expires_at: datetime | None = None,
        next_retry_at: datetime | None = None,
        at: datetime | None = None,
    ) -> "EvaluationJob":
        """Transition EvaluationJob to a valid target status and return updated instance."""
        validate_evaluation_job_transition(self.status, new_status)
        now = ensure_utc(at, "evaluation_job.updated_at") if at is not None else utc_now()
        next_started_at = self.started_at
        next_completed_at = self.completed_at
        next_attempt_count = self.attempt_count

        if new_status == EvaluationJobStatus.RUNNING:
            if next_started_at is None:
                next_started_at = now
            next_attempt_count += 1
        elif new_status in (
            EvaluationJobStatus.COMPLETED,
            EvaluationJobStatus.FAILED,
            EvaluationJobStatus.CANCELLED,
        ):
            next_completed_at = now
        elif new_status == EvaluationJobStatus.QUEUED and self.status == EvaluationJobStatus.FAILED:
            next_completed_at = None

        return EvaluationJob(
            id=self.id,
            call_id=self.call_id,
            evaluation_mode=self.evaluation_mode,
            policy_ids=self.policy_ids,
            status=new_status,
            attempt_count=next_attempt_count,
            max_attempts=self.max_attempts,
            evaluation_id=evaluation_id if evaluation_id is not None else self.evaluation_id,
            error_category=error_category,
            error_message=error_message,
            correlation_id=self.correlation_id,
            worker_id=worker_id,
            lease_expires_at=lease_expires_at,
            next_retry_at=next_retry_at,
            idempotency_key=self.idempotency_key,
            created_at=self.created_at,
            started_at=next_started_at,
            updated_at=now,
            completed_at=next_completed_at,
        )


@dataclass(frozen=True, slots=True)
class OutboxEvent:
    """Durable transactional outbox record decoupling DB commit from Redis dispatch."""

    aggregate_type: str
    aggregate_id: UUID
    event_type: str
    payload: dict[str, Any]
    id: UUID = field(default_factory=uuid4)
    status: OutboxEventStatus = OutboxEventStatus.PENDING
    attempt_count: int = 0
    available_at: datetime = field(default_factory=utc_now)
    published_at: datetime | None = None
    last_error: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        if not isinstance(self.status, OutboxEventStatus):
            object.__setattr__(self, "status", OutboxEventStatus(self.status))
        if self.attempt_count < 0:
            raise DomainValidationError("OutboxEvent attempt_count must be non-negative")
        object.__setattr__(
            self, "available_at", ensure_utc(self.available_at, "outbox.available_at")
        )
        object.__setattr__(self, "created_at", ensure_utc(self.created_at, "outbox.created_at"))
        object.__setattr__(self, "updated_at", ensure_utc(self.updated_at, "outbox.updated_at"))
        if self.published_at is not None:
            object.__setattr__(
                self, "published_at", ensure_utc(self.published_at, "outbox.published_at")
            )
