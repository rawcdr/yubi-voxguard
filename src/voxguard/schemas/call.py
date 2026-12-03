"""Pydantic request and response DTOs for call ingestion and retrieval."""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

from voxguard.domain.enums import AuditJobStatus, CallStatus, SpeakerRole
from voxguard.domain.models import AuditJob, Call, ConversationTurn


def _normalize_utc(dt: datetime) -> datetime:
    return dt.astimezone(UTC)


class TurnIngestRequest(BaseModel):
    """Incoming schema for a single conversation turn."""

    sequence_number: int = Field(..., ge=0, description="Deterministic turn index (0- or 1-based).")
    speaker: SpeakerRole
    content: str = Field(..., min_length=1, description="Verbatim transcript text for this turn.")
    timestamp: AwareDatetime = Field(..., description="Timezone-aware ISO-8601 turn timestamp.")

    @field_validator("content")
    @classmethod
    def _validate_non_blank_content(cls, value: str) -> str:
        # Validate non-blank without mutating original transcript characters.
        if not value.strip():
            raise ValueError("Turn content must not be whitespace-only")
        return value

    @field_validator("timestamp")
    @classmethod
    def _normalize_timestamp(cls, value: datetime) -> datetime:
        return _normalize_utc(value)


class CallIngestRequest(BaseModel):
    """Incoming payload for POST /api/v1/calls."""

    external_call_id: str = Field(..., min_length=1, max_length=255)
    started_at: AwareDatetime
    ended_at: AwareDatetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    source: Literal["transcript", "audio"] = Field(default="transcript")
    turns: list[TurnIngestRequest] = Field(default_factory=list)

    @field_validator("external_call_id")
    @classmethod
    def _validate_external_call_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("external_call_id must not be blank")
        return stripped

    @field_validator("started_at", "ended_at")
    @classmethod
    def _normalize_call_timestamps(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return _normalize_utc(value)

    @model_validator(mode="after")
    def _validate_call_payload(self) -> "CallIngestRequest":
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("ended_at cannot be earlier than started_at")
        if self.source == "transcript" and not self.turns:
            raise ValueError("turns must contain at least one item when source is 'transcript'")
        return self


class TurnResponse(BaseModel):
    """API representation of a ConversationTurn."""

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

    @classmethod
    def from_domain(cls, turn: ConversationTurn) -> "TurnResponse":
        """Build response schema from domain ConversationTurn."""
        return cls(
            id=turn.id,
            call_id=turn.call_id,
            sequence_number=turn.sequence_number,
            speaker=turn.speaker,
            content=turn.content,
            timestamp=turn.timestamp.astimezone(UTC),
            start_seconds=turn.start_seconds,
            end_seconds=turn.end_seconds,
            speaker_label=turn.speaker_label,
            confidence=turn.confidence,
        )


class AuditJobResponse(BaseModel):
    """API representation of an AuditJob."""

    id: UUID
    call_id: UUID
    status: AuditJobStatus
    created_at: datetime
    updated_at: datetime
    error: str | None = None

    @classmethod
    def from_domain(cls, job: AuditJob) -> "AuditJobResponse":
        """Build response schema from domain AuditJob."""
        return cls(
            id=job.id,
            call_id=job.call_id,
            status=job.status,
            created_at=job.created_at.astimezone(UTC),
            updated_at=job.updated_at.astimezone(UTC),
            error=job.error,
        )


class CallResponse(BaseModel):
    """API representation of a Call."""

    id: UUID
    external_call_id: str
    status: CallStatus
    started_at: datetime
    ended_at: datetime | None
    metadata: dict[str, Any]
    turn_count: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, call: Call) -> "CallResponse":
        """Build response schema from domain Call."""
        return cls(
            id=call.id,
            external_call_id=call.external_call_id,
            status=call.status,
            started_at=call.started_at.astimezone(UTC),
            ended_at=call.ended_at.astimezone(UTC) if call.ended_at is not None else None,
            metadata=dict(call.metadata),
            turn_count=call.turn_count,
            created_at=call.created_at.astimezone(UTC),
            updated_at=call.updated_at.astimezone(UTC),
        )


class CallIngestResponse(BaseModel):
    """Response payload returned after call ingestion or idempotent replay."""

    call: CallResponse
    audit_job: AuditJobResponse
    idempotent_replay: bool


class CallTurnsResponse(BaseModel):
    """Response payload for GET /api/v1/calls/{call_id}/turns."""

    call_id: UUID
    external_call_id: str
    turns: list[TurnResponse]
    total: int
