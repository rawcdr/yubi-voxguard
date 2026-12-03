"""Liveness, readiness, and bounded-cardinality operational monitoring endpoints."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel
from redis import Redis
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from voxguard import __version__
from voxguard.api.auth import require_dashboard_operator
from voxguard.api.dependencies import (
    get_db_session,
    get_evaluation_job_repository,
    get_evaluation_repository,
    get_redis_client,
)
from voxguard.core.config import Settings, get_settings
from voxguard.core.metrics import get_metrics_registry, render_prometheus_metrics
from voxguard.repositories.evaluation_job_repository import EvaluationJobRepository
from voxguard.repositories.evaluation_repository import EvaluationRepository
from voxguard.workers.redis_infra import check_redis_health, list_active_workers

router = APIRouter(tags=["Health & Monitoring"])


class HealthResponse(BaseModel):
    """Response payload for service liveness checks."""

    status: str
    app: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    """Dependency readiness response checking DB, Redis, and worker heartbeats."""

    status: str
    database_ok: bool
    redis_ok: bool
    workers_available: bool
    workers_active: int
    details: dict[str, str]


class OpsStatusResponse(BaseModel):
    """Operational metrics summary without high-cardinality IDs or secrets."""

    database_ok: bool
    redis_ok: bool
    workers_active: int
    workers: list[dict[str, Any]]
    evaluation_jobs_by_status: dict[str, int]
    outbox_events_by_status: dict[str, int]
    evaluations_by_status_mode: dict[str, int]
    semantic_failures_by_category: dict[str, int]
    runtime_counters: dict[str, Any]


@router.get("/health", response_model=HealthResponse, summary="Service health check")
async def health_check(
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """Return service liveness status and version metadata."""
    return HealthResponse(
        status="ok",
        app=settings.app_name,
        version=__version__,
        environment=settings.app_env,
    )


@router.get("/health/live", response_model=HealthResponse, summary="Service liveness probe")
async def liveness_check(
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """Return process liveness state without blocking on external dependencies."""
    return HealthResponse(
        status="alive",
        app=settings.app_name,
        version=__version__,
        environment=settings.app_env,
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse, "description": "Core dependency unavailable"}},
    summary="Service readiness probe",
)
def readiness_check(
    response: Response,
    session: Annotated[Session, Depends(get_db_session)],
    redis_client: Annotated[Redis, Depends(get_redis_client)],
    require_worker: Annotated[bool, Query()] = False,
) -> ReadinessResponse:
    """Verify PostgreSQL/SQLite connectivity, Redis responsiveness, and worker heartbeats."""
    details: dict[str, str] = {}
    database_ok = True
    try:
        session.execute(text("SELECT 1"))
        details["database"] = "ok"
    except SQLAlchemyError as exc:
        database_ok = False
        details["database"] = f"error:{type(exc).__name__}"

    redis_ok, redis_err = check_redis_health(redis_client)
    details["redis"] = "ok" if redis_ok else f"error:{redis_err or 'unavailable'}"

    workers_active = 0
    if redis_ok:
        _ok, workers = list_active_workers(redis_client)
        workers_active = len(workers)
    workers_available = workers_active > 0
    details["workers"] = "available" if workers_available else "unavailable"

    ready = database_ok and redis_ok and (workers_available if require_worker else True)
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(
        status="ready" if ready else "degraded",
        database_ok=database_ok,
        redis_ok=redis_ok,
        workers_available=workers_available,
        workers_active=workers_active,
        details=details,
    )


@router.get(
    "/api/v1/ops/status",
    response_model=OpsStatusResponse,
    summary="Operational queue, worker, and evaluation metrics summary",
)
def operational_status(
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    session: Annotated[Session, Depends(get_db_session)],
    redis_client: Annotated[Redis, Depends(get_redis_client)],
    job_repo: Annotated[EvaluationJobRepository, Depends(get_evaluation_job_repository)],
    eval_repo: Annotated[EvaluationRepository, Depends(get_evaluation_repository)],
) -> OpsStatusResponse:
    """Return bounded operational metrics across DB, Redis, and worker heartbeats."""
    database_ok = True
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        database_ok = False

    redis_ok, workers = list_active_workers(redis_client)
    job_counts, outbox_counts = job_repo.get_job_and_outbox_counts()
    eval_counts = eval_repo.get_evaluation_counts_by_status_mode()
    semantic_failures = eval_repo.get_semantic_failure_counts_by_category()
    snapshot = get_metrics_registry().snapshot()

    return OpsStatusResponse(
        database_ok=database_ok,
        redis_ok=redis_ok,
        workers_active=len(workers),
        workers=workers,
        evaluation_jobs_by_status=job_counts,
        outbox_events_by_status=outbox_counts,
        evaluations_by_status_mode={f"{s}:{m}": c for (s, m), c in eval_counts.items()},
        semantic_failures_by_category=semantic_failures,
        runtime_counters=snapshot,
    )


@router.get("/metrics", summary="Prometheus operational metrics")
def prometheus_metrics(
    redis_client: Annotated[Redis, Depends(get_redis_client)],
    job_repo: Annotated[EvaluationJobRepository, Depends(get_evaluation_job_repository)],
    eval_repo: Annotated[EvaluationRepository, Depends(get_evaluation_repository)],
) -> Response:
    """Expose bounded-cardinality Prometheus metrics in plain text exposition format."""
    _redis_ok, workers = list_active_workers(redis_client)
    job_counts, outbox_counts = job_repo.get_job_and_outbox_counts()
    eval_counts = eval_repo.get_evaluation_counts_by_status_mode()
    semantic_failures = eval_repo.get_semantic_failure_counts_by_category()
    snapshot = get_metrics_registry().snapshot()

    body = render_prometheus_metrics(
        job_counts=job_counts,
        outbox_counts=outbox_counts,
        evaluation_counts=eval_counts,
        semantic_failures_db=semantic_failures,
        active_workers=len(workers),
        registry_snapshot=snapshot,
    )
    return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")
