"""Explicit mappers between SQLAlchemy ORM rows and pure domain entities."""

from collections.abc import Sequence

from voxguard.db.models import (
    AuditJobORM,
    CallORM,
    ConversationTurnORM,
    TranscriptionRecordORM,
)
from voxguard.domain.enums import AuditJobStatus, CallStatus, SpeakerRole
from voxguard.domain.models import AuditJob, Call, Conversation, ConversationTurn
from voxguard.domain.transcription import (
    TranscriptionMetadata,
    TranscriptionResult,
    TranscriptSegment,
)


def turn_orm_to_domain(row: ConversationTurnORM) -> ConversationTurn:
    """Map ConversationTurnORM to immutable domain ConversationTurn."""
    return ConversationTurn(
        id=row.id,
        call_id=row.call_id,
        sequence_number=row.sequence_number,
        speaker=SpeakerRole(row.speaker),
        content=row.content,
        timestamp=row.timestamp,
        start_seconds=row.start_seconds,
        end_seconds=row.end_seconds,
        speaker_label=row.speaker_label,
        confidence=row.confidence,
    )


def call_orm_to_domain(row: CallORM, *, include_turns: bool = False) -> Call:
    """Map CallORM to domain Call aggregate without leaking ORM state."""
    conversation: Conversation | None = None
    if include_turns and row.conversation is not None:
        turns = tuple(turn_orm_to_domain(turn) for turn in row.turns)
        conversation = Conversation(
            id=row.conversation.id,
            call_id=row.id,
            turns=turns,
            created_at=row.conversation.created_at,
        )

    return Call(
        id=row.id,
        external_call_id=row.external_call_id,
        status=CallStatus(row.status),
        started_at=row.started_at,
        ended_at=row.ended_at,
        metadata=dict(row.call_metadata),
        conversation=conversation,
        idempotency_hash=row.idempotency_hash,
        turn_count=row.turn_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def audit_job_orm_to_domain(row: AuditJobORM) -> AuditJob:
    """Map AuditJobORM to domain AuditJob."""
    return AuditJob(
        id=row.id,
        call_id=row.call_id,
        status=AuditJobStatus(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        error=row.error,
    )


def transcription_orm_to_domain(
    record: TranscriptionRecordORM,
    turns: Sequence[ConversationTurnORM],
) -> TranscriptionResult:
    """Reconstruct normalized TranscriptionResult from persisted record and turns."""
    segments = tuple(
        TranscriptSegment(
            sequence_number=turn.sequence_number,
            start_seconds=turn.start_seconds if turn.start_seconds is not None else 0.0,
            end_seconds=(
                turn.end_seconds
                if turn.end_seconds is not None
                else (turn.start_seconds if turn.start_seconds is not None else 0.0)
            ),
            text=turn.content,
            speaker=SpeakerRole(turn.speaker),
            speaker_label=turn.speaker_label,
            confidence=turn.confidence,
        )
        for turn in sorted(turns, key=lambda item: item.sequence_number)
    )
    metadata = TranscriptionMetadata(
        provider=record.provider,
        model=record.model,
        language=record.language,
        duration_seconds=record.duration_seconds,
        source_format=record.source_format,
        sample_rate_hz=record.sample_rate_hz,
        channels=record.channels,
        diarized=record.diarized,
        segment_count=record.segment_count,
    )
    return TranscriptionResult(
        id=record.id,
        call_id=record.call_id,
        text=record.raw_text,
        segments=segments,
        metadata=metadata,
        audio_sha256=record.audio_sha256,
        created_at=record.created_at,
    )
