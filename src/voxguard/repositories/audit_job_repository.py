"""Transaction-safe repository for audit jobs."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from voxguard.core.exceptions import DatabaseOperationError, EntityNotFoundError
from voxguard.db.mappers import audit_job_orm_to_domain
from voxguard.db.models import AuditJobORM
from voxguard.domain.enums import AuditJobStatus
from voxguard.domain.models import AuditJob


class AuditJobRepository:
    """Repository for querying and updating AuditJob lifecycle records."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, job_id: UUID) -> AuditJob | None:
        """Fetch an AuditJob by primary UUID."""
        row = self._session.execute(
            select(AuditJobORM).where(AuditJobORM.id == job_id)
        ).scalar_one_or_none()
        if row is None:
            return None
        return audit_job_orm_to_domain(row)

    def get_latest_by_call_id(self, call_id: UUID) -> AuditJob | None:
        """Fetch the most recent AuditJob for a given call_id."""
        row = self._session.execute(
            select(AuditJobORM)
            .where(AuditJobORM.call_id == call_id)
            .order_by(AuditJobORM.created_at.desc(), AuditJobORM.id.desc())
            .limit(1)
        ).scalar_one_or_none()
        if row is None:
            return None
        return audit_job_orm_to_domain(row)

    def update_status(
        self,
        job_id: UUID,
        new_status: AuditJobStatus,
        *,
        error: str | None = None,
    ) -> AuditJob:
        """Validate transition rules and persist updated AuditJob status."""
        row = self._session.execute(
            select(AuditJobORM).where(AuditJobORM.id == job_id)
        ).scalar_one_or_none()
        if row is None:
            raise EntityNotFoundError(
                f"AuditJob {job_id} not found",
                details={"job_id": str(job_id)},
            )

        current_job = audit_job_orm_to_domain(row)
        updated_job = current_job.transition_to(new_status, error=error)

        row.status = updated_job.status.value
        row.error = updated_job.error
        row.updated_at = updated_job.updated_at

        try:
            self._session.commit()
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to update audit job status",
                details={"job_id": str(job_id), "error_type": type(exc).__name__},
            ) from exc

        return updated_job
