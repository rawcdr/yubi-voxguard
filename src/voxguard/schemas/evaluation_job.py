"""Pydantic request and response DTOs for asynchronous evaluation jobs."""

from datetime import UTC, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from voxguard.domain.enums import EvaluationJobStatus, EvaluationMode
from voxguard.domain.models import EvaluationJob


class CreateEvaluationJobRequest(BaseModel):
    """Request payload for POST /api/v1/calls/{call_id}/evaluation-jobs."""

    mode: EvaluationMode = Field(default=EvaluationMode.COMBINED)
    policy_ids: list[UUID] | None = Field(default=None)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class EvaluationJobResponse(BaseModel):
    """Authoritative async evaluation job representation."""

    id: UUID
    call_id: UUID
    status: EvaluationJobStatus
    evaluation_mode: EvaluationMode
    policy_ids: list[UUID] | None = None
    attempt_count: int
    max_attempts: int
    evaluation_id: UUID | None = None
    error_category: str | None = None
    error_message: str | None = None
    correlation_id: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    updated_at: datetime
    completed_at: datetime | None = None
    next_retry_at: datetime | None = None
    idempotent_replay: bool = False

    @classmethod
    def from_domain(
        cls,
        job: EvaluationJob,
        *,
        idempotent_replay: bool = False,
    ) -> "EvaluationJobResponse":
        """Build EvaluationJobResponse from domain EvaluationJob."""
        return cls(
            id=job.id,
            call_id=job.call_id,
            status=job.status,
            evaluation_mode=job.evaluation_mode,
            policy_ids=list(job.policy_ids) if job.policy_ids is not None else None,
            attempt_count=job.attempt_count,
            max_attempts=job.max_attempts,
            evaluation_id=job.evaluation_id,
            error_category=job.error_category,
            error_message=job.error_message,
            correlation_id=job.correlation_id,
            created_at=job.created_at.astimezone(UTC),
            started_at=job.started_at.astimezone(UTC) if job.started_at is not None else None,
            updated_at=job.updated_at.astimezone(UTC),
            completed_at=(
                job.completed_at.astimezone(UTC) if job.completed_at is not None else None
            ),
            next_retry_at=(
                job.next_retry_at.astimezone(UTC) if job.next_retry_at is not None else None
            ),
            idempotent_replay=idempotent_replay,
        )


class PaginatedEvaluationJobsResponse(BaseModel):
    """Paginated listing of async evaluation jobs for a call."""

    items: list[EvaluationJobResponse]
    total: int
    limit: int
    offset: int
