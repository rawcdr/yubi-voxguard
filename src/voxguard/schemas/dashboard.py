"""Pydantic DTOs for the VoxGuard Operations Dashboard & Auth endpoints."""

from datetime import UTC, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from voxguard.domain.enums import (
    EvaluationJobStatus,
    EvaluationMode,
    EvaluationStatus,
    FindingSource,
    OutboxEventStatus,
    SemanticEvaluationStatus,
    Severity,
)


def _utc(dt: datetime | None) -> datetime | None:
    return dt.astimezone(UTC) if dt is not None else None


class DashboardActivityPoint(BaseModel):
    """Hourly activity counts derived from persisted calls, evaluations, and findings."""

    bucket: str
    calls: int
    evaluations: int
    violations: int


class DashboardViolationSummary(BaseModel):
    """Data-minimized violation representation using short evidence snippets only."""

    id: UUID
    policy_id: UUID
    policy_name: str
    policy_version: int
    rule_id: str
    severity: Severity
    source: FindingSource
    call_id: UUID
    turn_id: UUID | None = None
    char_start: int | None = None
    char_end: int | None = None
    evidence_snippet: str
    reasoning_summary: str | None = None
    confidence: float | None = Field(
        default=None,
        description="Heuristic judge confidence signal in [0.0, 1.0], not calibrated probability.",
    )
    recommended_action: str | None = None
    timestamp: datetime


class PaginatedDashboardViolationsResponse(BaseModel):
    """Paginated global audit findings response for dashboard UI."""

    items: list[DashboardViolationSummary]
    total: int
    limit: int
    offset: int


class DashboardJobItem(BaseModel):
    """Global evaluation job table row for dashboard views."""

    id: UUID
    call_id: UUID
    external_call_id: str | None = None
    status: EvaluationJobStatus
    evaluation_mode: EvaluationMode
    attempt_count: int
    max_attempts: int
    evaluation_id: UUID | None = None
    error_category: str | None = None
    error_message: str | None = None
    failure_origin: str | None = None
    correlation_id: str | None = None
    worker_id: str | None = None
    queue_wait_ms: float | None = None
    execution_duration_ms: float | None = None
    created_at: datetime
    started_at: datetime | None = None
    updated_at: datetime
    completed_at: datetime | None = None
    next_retry_at: datetime | None = None


class PaginatedDashboardJobsResponse(BaseModel):
    """Paginated global evaluation jobs list."""

    items: list[DashboardJobItem]
    total: int
    limit: int
    offset: int


class DashboardOutboxEventSummary(BaseModel):
    """Sanitized transactional outbox dispatch attempt record."""

    id: UUID
    status: OutboxEventStatus
    attempt_count: int
    last_error: str | None = None
    available_at: datetime
    published_at: datetime | None = None
    created_at: datetime


class DashboardLinkedEvaluationSummary(BaseModel):
    """Compact linked EvaluationResult metadata for job detail inspection."""

    id: UUID
    status: EvaluationStatus
    score: float
    confidence: float
    evaluation_mode: EvaluationMode
    deterministic_status: EvaluationStatus
    semantic_status: SemanticEvaluationStatus
    violation_count: int
    deterministic_violation_count: int
    semantic_violation_count: int
    llm_model: str | None = None
    prompt_version: str | None = None
    semantic_error_category: str | None = None
    created_at: datetime


class DashboardJobDetailResponse(BaseModel):
    """Detailed job view separating dispatch attempts from evaluation outcomes."""

    job: DashboardJobItem
    outbox_events: list[DashboardOutboxEventSummary]
    evaluation: DashboardLinkedEvaluationSummary | None = None


class DashboardOverviewResponse(BaseModel):
    """KPI metrics, severity breakdowns, timeline, and recent snippets for Overview page."""

    total_calls: int
    total_evaluations: int
    total_violations: int
    severity_counts: dict[str, int]
    finding_source_counts: dict[str, int]
    job_status_counts: dict[str, int]
    outbox_status_counts: dict[str, int]
    workers_active: int
    workers_available: bool
    configured_worker_concurrency: int
    database_ok: bool
    redis_ok: bool
    activity_timeline: list[DashboardActivityPoint]
    recent_violations: list[DashboardViolationSummary]
    generated_at: datetime


class DashboardAuthSessionResponse(BaseModel):
    """Operator authentication state (never returns credentials or tokens)."""

    auth_required: bool
    authenticated: bool
    auth_mode: str
    username: str | None = None
    role: str | None = None


class DashboardLoginRequest(BaseModel):
    """Operator login payload."""

    username: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=256)
