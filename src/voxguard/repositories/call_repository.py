"""Transaction-safe repository for calls, conversations, turns, and transcriptions."""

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
from voxguard.db.mappers import (
    audit_job_orm_to_domain,
    call_orm_to_domain,
    transcription_orm_to_domain,
    turn_orm_to_domain,
)
from voxguard.db.models import (
    AuditJobORM,
    CallORM,
    ConversationORM,
    ConversationTurnORM,
    TranscriptionRecordORM,
)
from voxguard.domain.enums import CallStatus
from voxguard.domain.models import AuditJob, Call, ConversationTurn, utc_now
from voxguard.domain.transcription import TranscriptionResult


class CallRepository:
    """Repository encapsulating transactional Call, Turn, and Transcription persistence."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_call_bundle(
        self,
        call: Call,
        turns: Sequence[ConversationTurn],
        audit_job: AuditJob,
    ) -> tuple[Call, AuditJob]:
        """Atomically persist a Call, optional Conversation/turns, and initial AuditJob."""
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
        audit_job_orm = AuditJobORM(
            id=audit_job.id,
            call_id=call.id,
            status=audit_job.status.value,
            error=audit_job.error,
            created_at=audit_job.created_at,
            updated_at=audit_job.updated_at,
        )

        entities_to_add: list[object] = [call_orm, audit_job_orm]
        if call.conversation is not None:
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
                    start_seconds=turn.start_seconds,
                    end_seconds=turn.end_seconds,
                    speaker_label=turn.speaker_label,
                    confidence=turn.confidence,
                )
                for turn in turns
            ]
            entities_to_add.append(conversation_orm)
            entities_to_add.extend(turn_orms)

        try:
            self._session.add_all(entities_to_add)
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

    def attach_transcription_bundle(
        self,
        *,
        call_id: UUID,
        conversation_id: UUID,
        transcription: TranscriptionResult,
        turns: Sequence[ConversationTurn],
    ) -> tuple[Call, TranscriptionResult, list[ConversationTurn]]:
        """Atomically attach transcribed Conversation, turns, and metadata to an existing Call."""
        stmt = (
            select(CallORM)
            .where(CallORM.id == call_id)
            .options(
                selectinload(CallORM.conversation),
                selectinload(CallORM.transcription_record),
            )
        )
        call_orm = self._session.execute(stmt).scalar_one_or_none()
        if call_orm is None:
            raise EntityNotFoundError(
                f"Call {call_id} not found", details={"call_id": str(call_id)}
            )

        if (
            call_orm.transcription_record is not None
            or call_orm.conversation is not None
            or call_orm.turn_count > 0
        ):
            raise ConflictError(
                "Call already has an existing conversation or transcription; refusing to overwrite",
                details={"call_id": str(call_id)},
            )

        now = utc_now()
        conversation_orm = ConversationORM(
            id=conversation_id,
            call_id=call_id,
            created_at=now,
        )
        turn_orms = [
            ConversationTurnORM(
                id=turn.id,
                conversation_id=conversation_id,
                call_id=call_id,
                sequence_number=turn.sequence_number,
                speaker=turn.speaker.value,
                content=turn.content,
                timestamp=turn.timestamp,
                start_seconds=turn.start_seconds,
                end_seconds=turn.end_seconds,
                speaker_label=turn.speaker_label,
                confidence=turn.confidence,
            )
            for turn in turns
        ]
        meta = transcription.metadata
        record_orm = TranscriptionRecordORM(
            id=transcription.id,
            call_id=call_id,
            audio_sha256=transcription.audio_sha256,
            provider=meta.provider,
            model=meta.model,
            language=meta.language,
            duration_seconds=meta.duration_seconds,
            source_format=meta.source_format,
            sample_rate_hz=meta.sample_rate_hz,
            channels=meta.channels,
            diarized=meta.diarized,
            segment_count=meta.segment_count,
            raw_text=transcription.text,
            created_at=transcription.created_at,
        )
        call_orm.turn_count = len(turns)
        call_orm.updated_at = now

        try:
            self._session.add(conversation_orm)
            self._session.add_all(turn_orms)
            self._session.add(record_orm)
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                "Call transcription conflicted with existing conversation records",
                details={"call_id": str(call_id)},
            ) from exc
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to persist call transcription bundle",
                details={"call_id": str(call_id), "error_type": type(exc).__name__},
            ) from exc

        return (
            call_orm_to_domain(call_orm, include_turns=False),
            transcription_orm_to_domain(record_orm, turn_orms),
            [turn_orm_to_domain(row) for row in turn_orms],
        )

    def get_transcription_by_call_id(
        self,
        call_id: UUID,
    ) -> tuple[TranscriptionResult, list[ConversationTurn]] | None:
        """Fetch existing TranscriptionResult and ordered turns for a call, if present."""
        record = self._session.execute(
            select(TranscriptionRecordORM).where(TranscriptionRecordORM.call_id == call_id)
        ).scalar_one_or_none()
        if record is None:
            return None

        turn_rows = (
            self._session.execute(
                select(ConversationTurnORM)
                .where(ConversationTurnORM.call_id == call_id)
                .order_by(ConversationTurnORM.sequence_number.asc())
            )
            .scalars()
            .all()
        )
        return transcription_orm_to_domain(record, turn_rows), [
            turn_orm_to_domain(row) for row in turn_rows
        ]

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
