"""Pydantic response schemas for Phase 2 audio ingestion and transcription."""

from datetime import UTC, datetime
from uuid import UUID

from pydantic import BaseModel

from voxguard.domain.enums import SpeakerRole
from voxguard.domain.transcription import (
    TranscriptionMetadata,
    TranscriptionResult,
    TranscriptSegment,
)
from voxguard.schemas.call import AuditJobResponse, CallResponse, TurnResponse


class TranscriptSegmentSchema(BaseModel):
    """API schema representing a normalized timestamped speech segment."""

    sequence_number: int
    start_seconds: float
    end_seconds: float
    text: str
    speaker: SpeakerRole
    speaker_label: str | None = None
    confidence: float | None = None

    @classmethod
    def from_domain(cls, segment: TranscriptSegment) -> "TranscriptSegmentSchema":
        """Build API schema from domain TranscriptSegment."""
        return cls(
            sequence_number=segment.sequence_number,
            start_seconds=segment.start_seconds,
            end_seconds=segment.end_seconds,
            text=segment.text,
            speaker=segment.speaker,
            speaker_label=segment.speaker_label,
            confidence=segment.confidence,
        )


class TranscriptionMetadataSchema(BaseModel):
    """API schema representing STT provider and audio technical metadata."""

    provider: str
    model: str
    language: str | None = None
    duration_seconds: float | None = None
    source_format: str | None = None
    sample_rate_hz: int | None = None
    channels: int | None = None
    diarized: bool = False
    segment_count: int = 0

    @classmethod
    def from_domain(cls, meta: TranscriptionMetadata) -> "TranscriptionMetadataSchema":
        """Build API schema from domain TranscriptionMetadata."""
        return cls(
            provider=meta.provider,
            model=meta.model,
            language=meta.language,
            duration_seconds=meta.duration_seconds,
            source_format=meta.source_format,
            sample_rate_hz=meta.sample_rate_hz,
            channels=meta.channels,
            diarized=meta.diarized,
            segment_count=meta.segment_count,
        )


class TranscriptionResultSchema(BaseModel):
    """API schema representing normalized transcription output."""

    id: UUID
    call_id: UUID
    text: str
    segments: list[TranscriptSegmentSchema]
    metadata: TranscriptionMetadataSchema
    audio_sha256: str
    created_at: datetime

    @classmethod
    def from_domain(cls, result: TranscriptionResult) -> "TranscriptionResultSchema":
        """Build API schema from domain TranscriptionResult."""
        return cls(
            id=result.id,
            call_id=result.call_id,
            text=result.text,
            segments=[TranscriptSegmentSchema.from_domain(seg) for seg in result.segments],
            metadata=TranscriptionMetadataSchema.from_domain(result.metadata),
            audio_sha256=result.audio_sha256,
            created_at=result.created_at.astimezone(UTC),
        )


class AudioIngestionResponse(BaseModel):
    """Response payload for POST /api/v1/calls/{call_id}/audio."""

    call: CallResponse
    audit_job: AuditJobResponse | None = None
    transcription: TranscriptionResultSchema
    turns: list[TurnResponse]
    idempotent_replay: bool
