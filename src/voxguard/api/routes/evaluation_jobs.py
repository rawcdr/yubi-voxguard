"""Versioned REST endpoints for asynchronous evaluation jobs and safe retries."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Response, status

from voxguard.api.auth import require_dashboard_operator, require_trusted_origin
from voxguard.api.dependencies import get_evaluation_job_service
from voxguard.core.logging import get_correlation_id
from voxguard.domain.enums import EvaluationJobStatus, EvaluationMode
from voxguard.schemas.common import ErrorResponse
from voxguard.schemas.evaluation_job import (
    CreateEvaluationJobRequest,
    EvaluationJobResponse,
    PaginatedEvaluationJobsResponse,
)
from voxguard.services.evaluation_job_service import EvaluationJobService

router = APIRouter(prefix="/api/v1", tags=["Async Evaluation Jobs"])


@router.post(
    "/calls/{call_id}/evaluation-jobs",
    response_model=EvaluationJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        200: {"model": EvaluationJobResponse, "description": "Idempotent job replay"},
        404: {"model": ErrorResponse, "description": "Call or requested policy not found"},
    },
    summary="Queue an asynchronous evaluation job for a call",
)
def submit_evaluation_job(
    call_id: UUID,
    response: Response,
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    _origin_ok: Annotated[None, Depends(require_trusted_origin)],
    service: Annotated[EvaluationJobService, Depends(get_evaluation_job_service)],
    payload: Annotated[CreateEvaluationJobRequest | None, Body()] = None,
) -> EvaluationJobResponse:
    """Create a durable async evaluation job using transactional outbox dispatch."""
    mode = payload.mode if payload is not None else EvaluationMode.COMBINED
    policy_ids = payload.policy_ids if payload is not None else None
    idempotency_key = payload.idempotency_key if payload is not None else None

    job, replayed = service.submit_job(
        call_id,
        mode=mode,
        policy_ids=policy_ids,
        idempotency_key=idempotency_key,
        correlation_id=get_correlation_id(),
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
    return EvaluationJobResponse.from_domain(job, idempotent_replay=replayed)


@router.get(
    "/evaluation-jobs/{job_id}",
    response_model=EvaluationJobResponse,
    responses={404: {"model": ErrorResponse, "description": "EvaluationJob not found"}},
    summary="Get an async evaluation job by ID",
)
def get_evaluation_job(
    job_id: UUID,
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    service: Annotated[EvaluationJobService, Depends(get_evaluation_job_service)],
) -> EvaluationJobResponse:
    """Retrieve authoritative DB-backed evaluation job status and result linkage."""
    job = service.get_job(job_id)
    return EvaluationJobResponse.from_domain(job)


@router.get(
    "/calls/{call_id}/evaluation-jobs",
    response_model=PaginatedEvaluationJobsResponse,
    responses={404: {"model": ErrorResponse, "description": "Call not found"}},
    summary="List async evaluation jobs for a call",
)
def list_call_evaluation_jobs(
    call_id: UUID,
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    service: Annotated[EvaluationJobService, Depends(get_evaluation_job_service)],
    job_status: Annotated[EvaluationJobStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedEvaluationJobsResponse:
    """Return paginated async evaluation jobs for a call."""
    jobs, total = service.list_call_jobs(
        call_id,
        status=job_status,
        limit=limit,
        offset=offset,
    )
    return PaginatedEvaluationJobsResponse(
        items=[EvaluationJobResponse.from_domain(j) for j in jobs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/evaluation-jobs/{job_id}/retry",
    response_model=EvaluationJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        401: {"model": ErrorResponse, "description": "Operator authentication required"},
        404: {"model": ErrorResponse, "description": "EvaluationJob not found"},
        409: {"model": ErrorResponse, "description": "Job is not in failed state"},
    },
    summary="Safely retry an eligible failed evaluation job",
)
def retry_failed_evaluation_job(
    job_id: UUID,
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    _origin_ok: Annotated[None, Depends(require_trusted_origin)],
    service: Annotated[EvaluationJobService, Depends(get_evaluation_job_service)],
) -> EvaluationJobResponse:
    """Transition an eligible FAILED job back to QUEUED with a fresh outbox event."""
    retried = service.retry_failed_job(job_id, correlation_id=get_correlation_id())
    return EvaluationJobResponse.from_domain(retried)
