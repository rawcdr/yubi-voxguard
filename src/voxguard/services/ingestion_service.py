"""Service layer orchestrating idempotent call ingestion and query operations."""

import hashlib
import json
import logging
from uuid import UUID, uuid4

from voxguard.core.exceptions import ConflictError, EntityNotFoundError
from voxguard.domain.enums import AuditJobStatus, CallStatus
from voxguard.domain.models import AuditJob, Call, Conversation, ConversationTurn, utc_now
from voxguard.repositories.audit_job_repository import AuditJobRepository
from voxguard.repositories.call_repository import CallRepository
from voxguard.schemas.call import CallIngestRequest

logger = logging.getLogger(__name__)


def _compute_idempotency_hash(request: CallIngestRequest) -> str:
    """Compute a deterministic SHA-256 fingerprint for idempotent call ingestion."""
    canonical = {
        "external_call_id": request.external_call_id,
        "started_at": request.started_at.isoformat(),
        "ended_at": request.ended_at.isoformat() if request.ended_at is not None else None,
        "metadata": request.metadata,
        "source": request.source,
        "turns": [
            {
                "sequence_number": turn.sequence_number,
                "speaker": turn.speaker.value,
                "content": turn.content,
                "timestamp": turn.timestamp.isoformat(),
            }
            for turn in request.turns
        ],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class CallIngestionService:
    """Coordinates domain validation, idempotency checks, and atomic persistence."""

    def __init__(
        self,
        call_repository: CallRepository,
        audit_job_repository: AuditJobRepository,
    ) -> None:
        self._call_repo = call_repository
        self._audit_job_repo = audit_job_repository

    def ingest_call(self, request: CallIngestRequest) -> tuple[Call, AuditJob, bool]:
        """Ingest a structured call conversation idempotently.

        Returns (call, audit_job, idempotent_replay).
        """
        payload_hash = _compute_idempotency_hash(request)

        # Validate pure domain invariants before touching persistence.
        now = utc_now()
        call_id = uuid4()
        domain_turns: tuple[ConversationTurn, ...] = ()
        conversation: Conversation | None = None

        if request.turns:
            conversation_id = uuid4()
            domain_turns = tuple(
                ConversationTurn(
                    id=uuid4(),
                    call_id=call_id,
                    sequence_number=turn.sequence_number,
                    speaker=turn.speaker,
                    content=turn.content,
                    timestamp=turn.timestamp,
                )
                for turn in request.turns
            )
            conversation = Conversation(
                id=conversation_id,
                call_id=call_id,
                turns=domain_turns,
                created_at=now,
            )

        call = Call(
            id=call_id,
            external_call_id=request.external_call_id,
            status=CallStatus.INGESTED,
            started_at=request.started_at,
            ended_at=request.ended_at,
            metadata=dict(request.metadata),
            conversation=conversation,
            idempotency_hash=payload_hash,
            turn_count=len(domain_turns),
            created_at=now,
            updated_at=now,
        )
        audit_job = AuditJob(
            id=uuid4(),
            call_id=call_id,
            status=AuditJobStatus.PENDING,
            created_at=now,
            updated_at=now,
        )

        existing = self._call_repo.get_by_external_id(request.external_call_id)
        if existing is not None:
            return self._resolve_existing_call(existing, payload_hash)

        try:
            persisted_call, persisted_job = self._call_repo.create_call_bundle(
                call=call,
                turns=domain_turns,
                audit_job=audit_job,
            )
        except ConflictError:
            # Handle concurrent duplicate POST requests racing on unique external_call_id.
            winner = self._call_repo.get_by_external_id(request.external_call_id)
            if winner is not None:
                return self._resolve_existing_call(winner, payload_hash)
            raise

        logger.info(
            "Call ingested",
            extra={
                "event": "call.ingestion.created",
                "call_id": str(persisted_call.id),
                "external_call_id": persisted_call.external_call_id,
                "audit_job_id": str(persisted_job.id),
                "turn_count": persisted_call.turn_count,
            },
        )
        return persisted_call, persisted_job, False

    def _resolve_existing_call(
        self,
        existing: Call,
        payload_hash: str,
    ) -> tuple[Call, AuditJob, bool]:
        if existing.idempotency_hash != payload_hash:
            logger.warning(
                "Conflicting duplicate external_call_id",
                extra={
                    "event": "call.ingestion.conflict",
                    "call_id": str(existing.id),
                    "external_call_id": existing.external_call_id,
                },
            )
            raise ConflictError(
                f"Call with external_call_id '{existing.external_call_id}' already exists "
                "with a different payload",
                details={"external_call_id": existing.external_call_id},
            )

        existing_job = self._audit_job_repo.get_latest_by_call_id(existing.id)
        if existing_job is None:
            raise EntityNotFoundError(
                f"AuditJob for call {existing.id} not found",
                details={"call_id": str(existing.id)},
            )

        logger.info(
            "Idempotent call replay",
            extra={
                "event": "call.ingestion.replayed",
                "call_id": str(existing.id),
                "external_call_id": existing.external_call_id,
                "audit_job_id": str(existing_job.id),
            },
        )
        return existing, existing_job, True

    def list_calls(
        self,
        *,
        limit: int,
        offset: int,
        status: CallStatus | None = None,
    ) -> tuple[list[Call], int]:
        """List ingested calls with pagination and optional status filter."""
        return self._call_repo.list_calls(offset=offset, limit=limit, status=status)

    def get_call(self, call_id: UUID) -> Call:
        """Retrieve a call by UUID or raise EntityNotFoundError."""
        call = self._call_repo.get_by_id(call_id)
        if call is None:
            raise EntityNotFoundError(
                f"Call {call_id} not found",
                details={"call_id": str(call_id)},
            )
        return call

    def get_call_turns(self, call_id: UUID) -> tuple[Call, list[ConversationTurn]]:
        """Retrieve a call and its deterministically ordered turns."""
        call = self.get_call(call_id)
        turns = self._call_repo.get_turns_by_call_id(call_id)
        return call, turns

    def get_audit_job(self, job_id: UUID) -> AuditJob:
        """Retrieve an AuditJob by UUID or raise EntityNotFoundError."""
        job = self._audit_job_repo.get_by_id(job_id)
        if job is None:
            raise EntityNotFoundError(
                f"AuditJob {job_id} not found",
                details={"job_id": str(job_id)},
            )
        return job
