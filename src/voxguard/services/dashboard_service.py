"""Service layer orchestrating read-only dashboard aggregations with data minimization."""

from datetime import UTC, datetime
from uuid import UUID

from redis import Redis
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from voxguard.core.config import Settings
from voxguard.core.exceptions import DomainValidationError, EntityNotFoundError
from voxguard.db.models import EvaluationResultORM, ViolationORM
from voxguard.domain.enums import (
    EvaluationJobStatus,
    EvaluationMode,
    EvaluationStatus,
    FindingSource,
    SemanticEvaluationStatus,
    Severity,
)
from voxguard.domain.models import EvaluationJob
from voxguard.repositories.dashboard_repository import DashboardRepository
from voxguard.schemas.dashboard import (
    DashboardActivityPoint,
    DashboardJobDetailResponse,
    DashboardJobItem,
    DashboardLinkedEvaluationSummary,
    DashboardOutboxEventSummary,
    DashboardOverviewResponse,
    DashboardViolationSummary,
    PaginatedDashboardJobsResponse,
    PaginatedDashboardViolationsResponse,
)
from voxguard.workers.redis_infra import check_redis_health, list_active_workers

_MAX_SNIPPET_CHARS = 160


def _minimize_evidence(evidence: str) -> str:
    """Truncate matched evidence text to a short bounded snippet (never full transcript)."""
    normalized = " ".join(evidence.split())
    if len(normalized) <= _MAX_SNIPPET_CHARS:
        return normalized
    return f"{normalized[: _MAX_SNIPPET_CHARS - 3]}..."


def _failure_origin(error_category: str | None) -> str | None:
    if not error_category:
        return None
    if error_category in ("outbox_exhausted", "worker_crashed", "retry_exhausted"):
        return "dispatch"
    return "evaluation_provider"


def _to_job_item(job: EvaluationJob, external_call_id: str | None) -> DashboardJobItem:
    queue_wait_ms: float | None = None
    exec_ms: float | None = None
    if job.started_at is not None:
        queue_wait_ms = round(
            max(0.0, (job.started_at - job.created_at).total_seconds() * 1000.0), 2
        )
        if job.completed_at is not None:
            exec_ms = round(
                max(0.0, (job.completed_at - job.started_at).total_seconds() * 1000.0), 2
            )

    return DashboardJobItem(
        id=job.id,
        call_id=job.call_id,
        external_call_id=external_call_id,
        status=job.status,
        evaluation_mode=job.evaluation_mode,
        attempt_count=job.attempt_count,
        max_attempts=job.max_attempts,
        evaluation_id=job.evaluation_id,
        error_category=job.error_category,
        error_message=job.error_message,
        failure_origin=_failure_origin(job.error_category),
        correlation_id=job.correlation_id,
        worker_id=job.worker_id,
        queue_wait_ms=queue_wait_ms,
        execution_duration_ms=exec_ms,
        created_at=job.created_at.astimezone(UTC),
        started_at=job.started_at.astimezone(UTC) if job.started_at else None,
        updated_at=job.updated_at.astimezone(UTC),
        completed_at=job.completed_at.astimezone(UTC) if job.completed_at else None,
        next_retry_at=job.next_retry_at.astimezone(UTC) if job.next_retry_at else None,
    )


def _to_violation_summary(v: ViolationORM, policy_name: str) -> DashboardViolationSummary:
    return DashboardViolationSummary(
        id=v.id,
        policy_id=v.policy_id,
        policy_name=policy_name,
        policy_version=v.policy_version,
        rule_id=v.rule_id,
        severity=Severity(v.severity),
        source=FindingSource(v.source),
        call_id=v.call_id,
        turn_id=v.turn_id,
        char_start=v.char_start,
        char_end=v.char_end,
        evidence_snippet=_minimize_evidence(v.evidence),
        reasoning_summary=v.reasoning_summary,
        confidence=v.confidence,
        recommended_action=v.recommended_action,
        timestamp=v.timestamp.astimezone(UTC),
    )


def _to_linked_eval_summary(row: EvaluationResultORM) -> DashboardLinkedEvaluationSummary:
    return DashboardLinkedEvaluationSummary(
        id=row.id,
        status=EvaluationStatus(row.status),
        score=row.score,
        confidence=row.confidence,
        evaluation_mode=EvaluationMode(row.evaluation_mode),
        deterministic_status=EvaluationStatus(row.deterministic_status),
        semantic_status=SemanticEvaluationStatus(row.semantic_status),
        violation_count=row.violation_count,
        deterministic_violation_count=row.deterministic_violation_count,
        semantic_violation_count=row.semantic_violation_count,
        llm_model=row.llm_model,
        prompt_version=row.prompt_version,
        semantic_error_category=row.semantic_error_category,
        created_at=row.created_at.astimezone(UTC),
    )


class DashboardService:
    """Provides minimized operational views across calls, jobs, violations, and workers."""

    def __init__(
        self,
        *,
        session: Session,
        repository: DashboardRepository,
        redis_client: Redis,
        settings: Settings,
    ) -> None:
        self._session = session
        self._repo = repository
        self._redis = redis_client
        self._settings = settings

    def get_overview(self) -> DashboardOverviewResponse:
        """Assemble Overview KPIs, breakdowns, timeline, and recent violation snippets."""
        database_ok = True
        try:
            self._session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            database_ok = False

        redis_ok, _ = check_redis_health(self._redis)
        workers_active = 0
        if redis_ok:
            _ok, workers = list_active_workers(self._redis)
            workers_active = len(workers)

        totals = self._repo.get_totals_and_breakdowns()
        timeline = [DashboardActivityPoint(**pt) for pt in self._repo.get_activity_timeline()]
        recent_rows, _ = self._repo.list_violations_filtered(limit=6, offset=0)

        return DashboardOverviewResponse(
            total_calls=totals["total_calls"],
            total_evaluations=totals["total_evaluations"],
            total_violations=totals["total_violations"],
            severity_counts=totals["severity_counts"],
            finding_source_counts=totals["finding_source_counts"],
            job_status_counts=totals["job_status_counts"],
            outbox_status_counts=totals["outbox_status_counts"],
            workers_active=workers_active,
            workers_available=workers_active > 0,
            configured_worker_concurrency=self._settings.celery_worker_concurrency,
            database_ok=database_ok,
            redis_ok=redis_ok,
            activity_timeline=timeline,
            recent_violations=[_to_violation_summary(v, name) for v, name in recent_rows],
            generated_at=datetime.now(UTC),
        )

    def list_jobs(
        self,
        *,
        status: EvaluationJobStatus | None = None,
        mode: EvaluationMode | None = None,
        call_id: UUID | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> PaginatedDashboardJobsResponse:
        """Return paginated global evaluation jobs after validating date window bounds."""
        if date_from is not None and date_to is not None and date_from > date_to:
            raise DomainValidationError("date_from must not be later than date_to")
        rows, total = self._repo.list_jobs_filtered(
            status=status,
            mode=mode,
            call_id=call_id,
            date_from=date_from,
            date_to=date_to,
            limit=limit,
            offset=offset,
        )
        return PaginatedDashboardJobsResponse(
            items=[_to_job_item(job, ext_id) for job, ext_id in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_job_detail(self, job_id: UUID) -> DashboardJobDetailResponse:
        """Fetch full lifecycle, outbox delivery attempts, and linked evaluation summary."""
        ctx = self._repo.get_job_context(job_id)
        if ctx is None:
            raise EntityNotFoundError(
                f"EvaluationJob {job_id} not found",
                details={"job_id": str(job_id)},
            )
        job, ext_id, outbox_events, eval_orm = ctx
        return DashboardJobDetailResponse(
            job=_to_job_item(job, ext_id),
            outbox_events=[
                DashboardOutboxEventSummary(
                    id=ob.id,
                    status=ob.status,
                    attempt_count=ob.attempt_count,
                    last_error=ob.last_error,
                    available_at=ob.available_at.astimezone(UTC),
                    published_at=ob.published_at.astimezone(UTC) if ob.published_at else None,
                    created_at=ob.created_at.astimezone(UTC),
                )
                for ob in outbox_events
            ],
            evaluation=_to_linked_eval_summary(eval_orm) if eval_orm is not None else None,
        )

    def list_violations(
        self,
        *,
        severity: Severity | None = None,
        policy_id: UUID | None = None,
        source: FindingSource | None = None,
        call_id: UUID | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> PaginatedDashboardViolationsResponse:
        """Return paginated data-minimized violation snippets with server-side filters."""
        if date_from is not None and date_to is not None and date_from > date_to:
            raise DomainValidationError("date_from must not be later than date_to")
        rows, total = self._repo.list_violations_filtered(
            severity=severity,
            policy_id=policy_id,
            source=source,
            call_id=call_id,
            date_from=date_from,
            date_to=date_to,
            limit=limit,
            offset=offset,
        )
        return PaginatedDashboardViolationsResponse(
            items=[_to_violation_summary(v, policy_name) for v, policy_name in rows],
            total=total,
            limit=limit,
            offset=offset,
        )
