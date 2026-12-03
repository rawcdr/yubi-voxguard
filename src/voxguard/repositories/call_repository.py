"""Transaction-safe repository for calls, conversations, and turns."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from voxguard.core.exceptions import (
    ConflictError,
    DatabaseOperationError,
    EntityNotFoundError,
)
from voxguard.db.mappers import audit_job_orm_to_domain, call_orm_to_domain, turn_orm_to_domain
from voxguard.db.models import AuditJobORM, CallORM, ConversationORM, ConversationTurnORM
from voxguard.domain.enums import CallStatus
from voxguard.domain.models import AuditJob, Call, ConversationTurn


class CallRepository:
    """Repository encapsulating transactional Call and ConversationTurn persistence."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_call_bundle(
        self,
        call: Call,
        turns: Sequence[ConversationTurn],
        audit_job: AuditJob,
    ) -> tuple[Call, AuditJob]:
        """Atomically persist a Call, Conversation, turns, and initial AuditJob."""
        if call.conversation is None:
            raise ValueError("Call must include a Conversation aggregate before persistence")

        call_orm = CallORM(
            id=call.id,
            external_call_id=call.external_call_id,
            status=call.status.value,
            started_at=call.started_at,
            ended_at=call.ended_at,
            call_metadata=dict(call.metadata),
            idempotency_hash=call.idempotency_hash,
            turn_count=len(turns),
            created_at=call.created_at,
            updated_at=call.updated_at,
        )
        conversation_orm = ConversationORM(
            id=call.conversation.id,
            call_id=call.id,
            created_at=call.conversation.created_at,
        )
        turn_orms = [
            ConversationTurnORM(
                id=turn.id,
                conversation_id=call.conversation.id,
                call_id=call.id,
                sequence_number=turn.sequence_number,
                speaker=turn.speaker.value,
                content=turn.content,
                timestamp=turn.timestamp,
            )
            for turn in turns
        ]
        audit_job_orm = AuditJobORM(
            id=audit_job.id,
            call_id=call.id,
            status=audit_job.status.value,
            error=audit_job.error,
            created_at=audit_job.created_at,
            updated_at=audit_job.updated_at,
        )

        try:
            self._session.add(call_orm)
            self._session.add(conversation_orm)
            self._session.add_all(turn_orms)
            self._session.add(audit_job_orm)
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                "Call creation conflicted with existing uniqueness or relational constraint",
                details={"external_call_id": call.external_call_id},
            ) from exc
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to persist call ingestion bundle",
                details={
                    "external_call_id": call.external_call_id,
                    "error_type": type(exc).__name__,
                },
            ) from exc

        return call_orm_to_domain(call_orm, include_turns=False), audit_job_orm_to_domain(
            audit_job_orm
        )

    def get_by_id(self, call_id: UUID, *, include_turns: bool = False) -> Call | None:
        """Fetch a Call by primary UUID."""
        stmt = select(CallORM).where(CallORM.id == call_id)
        if include_turns:
            stmt = stmt.options(selectinload(CallORM.conversation), selectinload(CallORM.turns))
        row = self._session.execute(stmt).scalar_one_or_none()
        if row is None:
            return None
        return call_orm_to_domain(row, include_turns=include_turns)

    def get_by_external_id(
        self,
        external_call_id: str,
        *,
        include_turns: bool = False,
    ) -> Call | None:
        """Fetch a Call by its unique external_call_id."""
        stmt = select(CallORM).where(CallORM.external_call_id == external_call_id)
        if include_turns:
            stmt = stmt.options(selectinload(CallORM.conversation), selectinload(CallORM.turns))
        row = self._session.execute(stmt).scalar_one_or_none()
        if row is None:
            return None
        return call_orm_to_domain(row, include_turns=include_turns)

    def list_calls(
        self,
        *,
        offset: int = 0,
        limit: int = 20,
        status: CallStatus | None = None,
    ) -> tuple[list[Call], int]:
        """Return deterministically ordered paginated calls and total count."""
        filters = []
        if status is not None:
            filters.append(CallORM.status == status.value)

        count_stmt = select(func.count()).select_from(CallORM)
        data_stmt = select(CallORM)
        if filters:
            count_stmt = count_stmt.where(*filters)
            data_stmt = data_stmt.where(*filters)

        total = int(self._session.execute(count_stmt).scalar_one())
        rows = (
            self._session.execute(
                data_stmt.order_by(CallORM.created_at.desc(), CallORM.id.desc())
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return [call_orm_to_domain(row, include_turns=False) for row in rows], total

    def get_turns_by_call_id(self, call_id: UUID) -> list[ConversationTurn]:
        """Return ordered conversation turns for an existing call."""
        exists = self._session.execute(
            select(CallORM.id).where(CallORM.id == call_id)
        ).scalar_one_or_none()
        if exists is None:
            raise EntityNotFoundError(
                f"Call {call_id} not found",
                details={"call_id": str(call_id)},
            )

        rows = (
            self._session.execute(
                select(ConversationTurnORM)
                .where(ConversationTurnORM.call_id == call_id)
                .order_by(ConversationTurnORM.sequence_number.asc())
            )
            .scalars()
            .all()
        )
        return [turn_orm_to_domain(row) for row in rows]
