"""Transaction-safe repository for async evaluation jobs, atomic leases, and outbox."""

from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from voxguard.core.exceptions import ConflictError, DatabaseOperationError, EntityNotFoundError
from voxguard.db.mappers import evaluation_job_orm_to_domain, outbox_event_orm_to_domain
from voxguard.db.models import EvaluationJobORM, OutboxEventORM
from voxguard.domain.enums import (
    EvaluationJobStatus,
    OutboxEventStatus,
    validate_evaluation_job_transition,
)
from voxguard.domain.models import EvaluationJob, OutboxEvent


class EvaluationJobRepository:
    """Repository managing durable EvaluationJob state and OutboxEvent delivery."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def _is_postgres(self) -> bool:
        bind = self._session.get_bind()
        return bind is not None and bind.dialect.name == "postgresql"

    def create_job_with_outbox(
        self,
        *,
        job: EvaluationJob,
        outbox_event: OutboxEvent,
    ) -> tuple[EvaluationJob, OutboxEvent]:
        """Atomically persist a new EvaluationJob and its transactional OutboxEvent."""
        job_row = EvaluationJobORM(
            id=job.id,
            call_id=job.call_id,
            evaluation_mode=job.evaluation_mode.value,
            policy_ids=[str(pid) for pid in job.policy_ids] if job.policy_ids else None,
            status=job.status.value,
            attempt_count=job.attempt_count,
            max_attempts=job.max_attempts,
            evaluation_id=job.evaluation_id,
            error_category=job.error_category,
            error_message=job.error_message,
            correlation_id=job.correlation_id,
            worker_id=job.worker_id,
            lease_expires_at=job.lease_expires_at,
            next_retry_at=job.next_retry_at,
            idempotency_key=job.idempotency_key,
            created_at=job.created_at,
            started_at=job.started_at,
            updated_at=job.updated_at,
            completed_at=job.completed_at,
        )
        outbox_row = OutboxEventORM(
            id=outbox_event.id,
            aggregate_type=outbox_event.aggregate_type,
            aggregate_id=outbox_event.aggregate_id,
            event_type=outbox_event.event_type,
            payload=dict(outbox_event.payload),
            status=outbox_event.status.value,
            attempt_count=outbox_event.attempt_count,
            available_at=outbox_event.available_at,
            published_at=outbox_event.published_at,
            last_error=outbox_event.last_error,
            created_at=outbox_event.created_at,
            updated_at=outbox_event.updated_at,
        )
        try:
            self._session.add(job_row)
            self._session.add(outbox_row)
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                "EvaluationJob conflicted with an existing idempotency key",
                details={"call_id": str(job.call_id)},
            ) from exc
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to persist evaluation job and outbox event",
                details={"call_id": str(job.call_id), "error_type": type(exc).__name__},
            ) from exc

        return evaluation_job_orm_to_domain(job_row), outbox_event_orm_to_domain(outbox_row)

    def get_job_by_id(self, job_id: UUID) -> EvaluationJob | None:
        """Fetch an EvaluationJob by UUID."""
        row = self._session.execute(
            select(EvaluationJobORM).where(EvaluationJobORM.id == job_id)
        ).scalar_one_or_none()
        return evaluation_job_orm_to_domain(row) if row is not None else None

    def get_job_by_idempotency_key(
        self,
        *,
        call_id: UUID,
        idempotency_key: str,
    ) -> EvaluationJob | None:
        """Fetch an existing EvaluationJob by (call_id, idempotency_key)."""
        row = self._session.execute(
            select(EvaluationJobORM).where(
                EvaluationJobORM.call_id == call_id,
                EvaluationJobORM.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        return evaluation_job_orm_to_domain(row) if row is not None else None

    def list_jobs_by_call(
        self,
        call_id: UUID,
        *,
        status: EvaluationJobStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[EvaluationJob], int]:
        """List paginated async EvaluationJob rows for a call."""
        filters = [EvaluationJobORM.call_id == call_id]
        if status is not None:
            filters.append(EvaluationJobORM.status == status.value)

        total = int(
            self._session.execute(
                select(func.count()).select_from(EvaluationJobORM).where(*filters)
            ).scalar_one()
        )
        rows = (
            self._session.execute(
                select(EvaluationJobORM)
                .where(*filters)
                .order_by(EvaluationJobORM.created_at.desc(), EvaluationJobORM.id.desc())
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return [evaluation_job_orm_to_domain(row) for row in rows], total

    def get_outbox_event_by_id(self, event_id: UUID) -> OutboxEvent | None:
        """Fetch an OutboxEvent by UUID."""
        row = self._session.execute(
            select(OutboxEventORM).where(OutboxEventORM.id == event_id)
        ).scalar_one_or_none()
        return outbox_event_orm_to_domain(row) if row is not None else None

    def list_outbox_events_for_job(self, job_id: UUID) -> list[OutboxEvent]:
        """List all OutboxEvent rows created for an EvaluationJob."""
        rows = (
            self._session.execute(
                select(OutboxEventORM)
                .where(
                    OutboxEventORM.aggregate_type == "evaluation_job",
                    OutboxEventORM.aggregate_id == job_id,
                )
                .order_by(OutboxEventORM.created_at.asc(), OutboxEventORM.id.asc())
            )
            .scalars()
            .all()
        )
        return [outbox_event_orm_to_domain(row) for row in rows]

    def fetch_pending_outbox_events(
        self,
        *,
        now: datetime,
        limit: int = 50,
    ) -> list[OutboxEvent]:
        """Fetch pending due outbox events using SKIP LOCKED when supported by PostgreSQL."""
        stmt = (
            select(OutboxEventORM)
            .where(
                OutboxEventORM.status == OutboxEventStatus.PENDING.value,
                OutboxEventORM.available_at <= now,
            )
            .order_by(OutboxEventORM.available_at.asc(), OutboxEventORM.created_at.asc())
            .limit(limit)
        )
        if self._is_postgres():
            stmt = stmt.with_for_update(skip_locked=True)
        rows = self._session.execute(stmt).scalars().all()
        return [outbox_event_orm_to_domain(row) for row in rows]

    def mark_outbox_published(
        self,
        *,
        event_id: UUID,
        published_at: datetime,
    ) -> bool:
        """Atomically record outbox publication and mark queued/retrying job as dispatched."""
        outbox_stmt = (
            update(OutboxEventORM)
            .where(
                OutboxEventORM.id == event_id,
                OutboxEventORM.status == OutboxEventStatus.PENDING.value,
            )
            .values(
                status=OutboxEventStatus.PUBLISHED.value,
                published_at=published_at,
                last_error=None,
                updated_at=published_at,
            )
        )
        res = self._session.execute(outbox_stmt)
        rowcount = int(getattr(res, "rowcount", 0) or 0)
        if rowcount == 0:
            self._session.rollback()
            return False

        event_row = self._session.execute(
            select(OutboxEventORM).where(OutboxEventORM.id == event_id)
        ).scalar_one_or_none()
        if event_row is not None:
            job_stmt = (
                update(EvaluationJobORM)
                .where(
                    EvaluationJobORM.id == event_row.aggregate_id,
                    EvaluationJobORM.status.in_(
                        [EvaluationJobStatus.QUEUED.value, EvaluationJobStatus.RETRYING.value]
                    ),
                )
                .values(
                    status=EvaluationJobStatus.DISPATCHED.value,
                    updated_at=published_at,
                )
            )
            self._session.execute(job_stmt)

        try:
            self._session.commit()
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to mark outbox event published",
                details={"event_id": str(event_id), "error_type": type(exc).__name__},
            ) from exc
        return True

    def mark_outbox_retry(
        self,
        *,
        event_id: UUID,
        last_error: str,
        next_available_at: datetime,
        updated_at: datetime,
        max_outbox_attempts: int = 10,
    ) -> OutboxEventStatus:
        """Record transient dispatch failure or transition job to FAILED when outbox exhausts."""
        row = self._session.execute(
            select(OutboxEventORM).where(OutboxEventORM.id == event_id)
        ).scalar_one_or_none()
        if row is None or row.status != OutboxEventStatus.PENDING.value:
            return OutboxEventStatus(row.status) if row is not None else OutboxEventStatus.FAILED

        next_attempt = row.attempt_count + 1
        row.attempt_count = next_attempt
        row.last_error = last_error[:255]
        row.updated_at = updated_at
        if next_attempt >= max_outbox_attempts:
            row.status = OutboxEventStatus.FAILED.value
            job_stmt = (
                update(EvaluationJobORM)
                .where(
                    EvaluationJobORM.id == row.aggregate_id,
                    EvaluationJobORM.status.in_(
                        [
                            EvaluationJobStatus.QUEUED.value,
                            EvaluationJobStatus.DISPATCHED.value,
                            EvaluationJobStatus.RETRYING.value,
                        ]
                    ),
                )
                .values(
                    status=EvaluationJobStatus.FAILED.value,
                    error_category="outbox_exhausted",
                    error_message="Broker dispatch retries exhausted before worker execution",
                    next_retry_at=None,
                    completed_at=updated_at,
                    updated_at=updated_at,
                )
            )
            self._session.execute(job_stmt)
        else:
            row.available_at = next_available_at

        try:
            self._session.commit()
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to update outbox retry metadata",
                details={"event_id": str(event_id), "error_type": type(exc).__name__},
            ) from exc
        return OutboxEventStatus(row.status)

    def claim_job_for_execution(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        lease_seconds: int,
        now: datetime,
    ) -> EvaluationJob | None:
        """Atomically claim a queued/dispatched/retrying job using fenced conditional update."""
        lease_expires = now + timedelta(seconds=lease_seconds)
        claim_stmt = (
            update(EvaluationJobORM)
            .where(
                EvaluationJobORM.id == job_id,
                EvaluationJobORM.status.in_(
                    [
                        EvaluationJobStatus.QUEUED.value,
                        EvaluationJobStatus.DISPATCHED.value,
                        EvaluationJobStatus.RETRYING.value,
                    ]
                ),
                EvaluationJobORM.attempt_count < EvaluationJobORM.max_attempts,
            )
            .values(
                status=EvaluationJobStatus.RUNNING.value,
                attempt_count=EvaluationJobORM.attempt_count + 1,
                worker_id=worker_id,
                started_at=func.coalesce(EvaluationJobORM.started_at, now),
                lease_expires_at=lease_expires,
                next_retry_at=None,
                error_category=None,
                error_message=None,
                updated_at=now,
            )
        )
        try:
            res = self._session.execute(claim_stmt)
            rowcount = int(getattr(res, "rowcount", 0) or 0)
            if rowcount != 1:
                self._session.rollback()
                return None
            self._session.commit()
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to claim evaluation job",
                details={"job_id": str(job_id), "error_type": type(exc).__name__},
            ) from exc

        return self.get_job_by_id(job_id)

    def complete_job(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        evaluation_id: UUID,
        completed_at: datetime,
    ) -> EvaluationJob:
        """Mark a running job completed with its resulting EvaluationResult ID."""
        row = self._session.execute(
            select(EvaluationJobORM).where(EvaluationJobORM.id == job_id)
        ).scalar_one_or_none()
        if row is None:
            raise EntityNotFoundError(
                f"EvaluationJob {job_id} not found",
                details={"job_id": str(job_id)},
            )
        validate_evaluation_job_transition(
            EvaluationJobStatus(row.status), EvaluationJobStatus.COMPLETED
        )
        stmt = (
            update(EvaluationJobORM)
            .where(
                EvaluationJobORM.id == job_id,
                EvaluationJobORM.status == EvaluationJobStatus.RUNNING.value,
                EvaluationJobORM.worker_id == worker_id,
            )
            .values(
                status=EvaluationJobStatus.COMPLETED.value,
                evaluation_id=evaluation_id,
                worker_id=None,
                lease_expires_at=None,
                error_category=None,
                error_message=None,
                updated_at=completed_at,
                completed_at=completed_at,
            )
        )
        res = self._session.execute(stmt)
        if int(getattr(res, "rowcount", 0) or 0) != 1:
            self._session.rollback()
            raise ConflictError(
                "Job completion conflicted with another worker or stale lease",
                details={"job_id": str(job_id)},
            )
        self._session.commit()
        updated = self.get_job_by_id(job_id)
        if updated is None:
            raise EntityNotFoundError(f"EvaluationJob {job_id} not found")
        return updated

    def schedule_job_retry(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        error_category: str,
        error_message: str,
        next_retry_at: datetime,
        now: datetime,
        evaluation_id: UUID | None,
        outbox_event: OutboxEvent,
    ) -> EvaluationJob:
        """Transition running job -> retrying and enqueue delayed outbox event atomically."""
        stmt = (
            update(EvaluationJobORM)
            .where(
                EvaluationJobORM.id == job_id,
                EvaluationJobORM.status == EvaluationJobStatus.RUNNING.value,
                EvaluationJobORM.worker_id == worker_id,
            )
            .values(
                status=EvaluationJobStatus.RETRYING.value,
                evaluation_id=evaluation_id,
                error_category=error_category[:64],
                error_message=error_message[:500],
                worker_id=None,
                lease_expires_at=None,
                next_retry_at=next_retry_at,
                updated_at=now,
            )
        )
        res = self._session.execute(stmt)
        if int(getattr(res, "rowcount", 0) or 0) != 1:
            self._session.rollback()
            raise ConflictError(
                "Job retry scheduling conflicted with another worker or stale lease",
                details={"job_id": str(job_id)},
            )

        outbox_row = OutboxEventORM(
            id=outbox_event.id,
            aggregate_type=outbox_event.aggregate_type,
            aggregate_id=outbox_event.aggregate_id,
            event_type=outbox_event.event_type,
            payload=dict(outbox_event.payload),
            status=OutboxEventStatus.PENDING.value,
            attempt_count=0,
            available_at=outbox_event.available_at,
            published_at=None,
            last_error=None,
            created_at=now,
            updated_at=now,
        )
        try:
            self._session.add(outbox_row)
            self._session.commit()
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to schedule evaluation job retry",
                details={"job_id": str(job_id), "error_type": type(exc).__name__},
            ) from exc

        updated = self.get_job_by_id(job_id)
        if updated is None:
            raise EntityNotFoundError(f"EvaluationJob {job_id} not found")
        return updated

    def fail_job(
        self,
        *,
        job_id: UUID,
        worker_id: str | None,
        error_category: str,
        error_message: str,
        completed_at: datetime,
        evaluation_id: UUID | None = None,
    ) -> EvaluationJob:
        """Mark an active EvaluationJob permanently FAILED with safe failure details."""
        filters = [
            EvaluationJobORM.id == job_id,
            EvaluationJobORM.status == EvaluationJobStatus.RUNNING.value,
        ]
        if worker_id is not None:
            filters.append(EvaluationJobORM.worker_id == worker_id)

        stmt = (
            update(EvaluationJobORM)
            .where(*filters)
            .values(
                status=EvaluationJobStatus.FAILED.value,
                evaluation_id=evaluation_id,
                error_category=error_category[:64],
                error_message=error_message[:500],
                worker_id=None,
                lease_expires_at=None,
                next_retry_at=None,
                updated_at=completed_at,
                completed_at=completed_at,
            )
        )
        try:
            res = self._session.execute(stmt)
            if int(getattr(res, "rowcount", 0) or 0) != 1:
                self._session.rollback()
                raise ConflictError(
                    "Job failure update conflicted with another worker or non-running state",
                    details={"job_id": str(job_id)},
                )
            self._session.commit()
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to mark evaluation job failed",
                details={"job_id": str(job_id), "error_type": type(exc).__name__},
            ) from exc

        updated = self.get_job_by_id(job_id)
        if updated is None:
            raise EntityNotFoundError(f"EvaluationJob {job_id} not found")
        return updated

    def manual_retry_failed_job(
        self,
        *,
        job_id: UUID,
        outbox_event: OutboxEvent,
        now: datetime,
    ) -> EvaluationJob:
        """Re-queue an eligible FAILED EvaluationJob and insert a fresh outbox event."""
        row = self._session.execute(
            select(EvaluationJobORM).where(EvaluationJobORM.id == job_id)
        ).scalar_one_or_none()
        if row is None:
            raise EntityNotFoundError(
                f"EvaluationJob {job_id} not found",
                details={"job_id": str(job_id)},
            )
        validate_evaluation_job_transition(
            EvaluationJobStatus(row.status), EvaluationJobStatus.QUEUED
        )

        new_max_attempts = (
            row.attempt_count + 1 if row.attempt_count >= row.max_attempts else row.max_attempts
        )
        stmt = (
            update(EvaluationJobORM)
            .where(
                EvaluationJobORM.id == job_id,
                EvaluationJobORM.status == EvaluationJobStatus.FAILED.value,
            )
            .values(
                status=EvaluationJobStatus.QUEUED.value,
                max_attempts=new_max_attempts,
                error_category=None,
                error_message=None,
                worker_id=None,
                lease_expires_at=None,
                next_retry_at=None,
                completed_at=None,
                updated_at=now,
            )
        )
        res = self._session.execute(stmt)
        if int(getattr(res, "rowcount", 0) or 0) != 1:
            self._session.rollback()
            raise ConflictError(
                "Concurrent state change prevented manual job retry",
                details={"job_id": str(job_id)},
            )

        outbox_row = OutboxEventORM(
            id=outbox_event.id,
            aggregate_type=outbox_event.aggregate_type,
            aggregate_id=outbox_event.aggregate_id,
            event_type=outbox_event.event_type,
            payload=dict(outbox_event.payload),
            status=OutboxEventStatus.PENDING.value,
            attempt_count=0,
            available_at=now,
            published_at=None,
            last_error=None,
            created_at=now,
            updated_at=now,
        )
        try:
            self._session.add(outbox_row)
            self._session.commit()
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to re-queue evaluation job",
                details={"job_id": str(job_id), "error_type": type(exc).__name__},
            ) from exc

        updated = self.get_job_by_id(job_id)
        if updated is None:
            raise EntityNotFoundError(f"EvaluationJob {job_id} not found")
        return updated

    def recover_stale_running_jobs(
        self,
        *,
        now: datetime,
        retry_base_seconds: float,
        build_retry_outbox: Callable[[EvaluationJobORM, datetime], OutboxEvent],
    ) -> tuple[int, int]:
        """Recover running jobs whose worker leases expired after a crash.

        Returns (requeued_count, failed_exhausted_count).
        """
        stale_rows = (
            self._session.execute(
                select(EvaluationJobORM)
                .where(
                    EvaluationJobORM.status == EvaluationJobStatus.RUNNING.value,
                    EvaluationJobORM.lease_expires_at.is_not(None),
                    EvaluationJobORM.lease_expires_at < now,
                )
                .order_by(EvaluationJobORM.lease_expires_at.asc())
            )
            .scalars()
            .all()
        )
        requeued = 0
        exhausted = 0
        for row in stale_rows:
            if row.attempt_count < row.max_attempts:
                delay = retry_base_seconds * (2 ** max(0, row.attempt_count - 1))
                next_retry_at = now + timedelta(seconds=delay)
                res = self._session.execute(
                    update(EvaluationJobORM)
                    .where(
                        EvaluationJobORM.id == row.id,
                        EvaluationJobORM.status == EvaluationJobStatus.RUNNING.value,
                        EvaluationJobORM.lease_expires_at < now,
                    )
                    .values(
                        status=EvaluationJobStatus.RETRYING.value,
                        worker_id=None,
                        lease_expires_at=None,
                        error_category="worker_crashed",
                        error_message="Worker lease expired before job completion",
                        next_retry_at=next_retry_at,
                        updated_at=now,
                    )
                )
                if int(getattr(res, "rowcount", 0) or 0) == 1:
                    outbox_ev = build_retry_outbox(row, next_retry_at)
                    self._session.add(
                        OutboxEventORM(
                            id=outbox_ev.id,
                            aggregate_type=outbox_ev.aggregate_type,
                            aggregate_id=outbox_ev.aggregate_id,
                            event_type=outbox_ev.event_type,
                            payload=dict(outbox_ev.payload),
                            status=OutboxEventStatus.PENDING.value,
                            attempt_count=0,
                            available_at=next_retry_at,
                            published_at=None,
                            last_error=None,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    self._session.commit()
                    requeued += 1
                else:
                    self._session.rollback()
            else:
                res = self._session.execute(
                    update(EvaluationJobORM)
                    .where(
                        EvaluationJobORM.id == row.id,
                        EvaluationJobORM.status == EvaluationJobStatus.RUNNING.value,
                        EvaluationJobORM.lease_expires_at < now,
                    )
                    .values(
                        status=EvaluationJobStatus.FAILED.value,
                        worker_id=None,
                        lease_expires_at=None,
                        error_category="retry_exhausted",
                        error_message="Worker lease expired and max_attempts reached",
                        next_retry_at=None,
                        updated_at=now,
                        completed_at=now,
                    )
                )
                if int(getattr(res, "rowcount", 0) or 0) == 1:
                    self._session.commit()
                    exhausted += 1
                else:
                    self._session.rollback()
        return requeued, exhausted

    def get_job_and_outbox_counts(self) -> tuple[dict[str, int], dict[str, int]]:
        """Return bounded counts of evaluation_jobs and outbox_events grouped by status."""
        job_rows = self._session.execute(
            select(EvaluationJobORM.status, func.count()).group_by(EvaluationJobORM.status)
        ).all()
        outbox_rows = self._session.execute(
            select(OutboxEventORM.status, func.count()).group_by(OutboxEventORM.status)
        ).all()
        return (
            {str(status_val): int(cnt) for status_val, cnt in job_rows},
            {str(status_val): int(cnt) for status_val, cnt in outbox_rows},
        )
