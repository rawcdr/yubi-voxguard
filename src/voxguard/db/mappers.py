"""Explicit mappers between SQLAlchemy ORM rows and pure domain entities."""

from voxguard.db.models import AuditJobORM, CallORM, ConversationTurnORM
from voxguard.domain.enums import AuditJobStatus, CallStatus, SpeakerRole
from voxguard.domain.models import AuditJob, Call, Conversation, ConversationTurn


def turn_orm_to_domain(row: ConversationTurnORM) -> ConversationTurn:
    """Map ConversationTurnORM to immutable domain ConversationTurn."""
    return ConversationTurn(
        id=row.id,
        call_id=row.call_id,
        sequence_number=row.sequence_number,
        speaker=SpeakerRole(row.speaker),
        content=row.content,
        timestamp=row.timestamp,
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
