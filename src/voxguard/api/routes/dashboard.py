"""Protected dashboard aggregation and HMAC HttpOnly session authentication routes."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import AwareDatetime
from redis import Redis

from voxguard.api.auth import (
    CSRF_HEADER_NAME,
    DASHBOARD_CSRF_COOKIE,
    DASHBOARD_SESSION_COOKIE,
    clear_login_failures,
    create_session_token,
    enforce_login_rate_limit,
    generate_csrf_token,
    record_login_failure,
    require_dashboard_operator,
    require_trusted_origin,
    resolve_optional_session,
    revoke_session_token,
    verify_operator_credentials,
)
from voxguard.api.dependencies import get_dashboard_service, get_redis_client
from voxguard.core.config import Settings, get_settings
from voxguard.domain.enums import EvaluationJobStatus, EvaluationMode, FindingSource, Severity
from voxguard.schemas.common import ErrorResponse
from voxguard.schemas.dashboard import (
    DashboardAuthSessionResponse,
    DashboardJobDetailResponse,
    DashboardLoginRequest,
    DashboardOverviewResponse,
    PaginatedDashboardJobsResponse,
    PaginatedDashboardViolationsResponse,
)
from voxguard.services.dashboard_service import DashboardService

router = APIRouter(prefix="/api/v1/dashboard", tags=["Operations Dashboard"])


@router.get(
    "/auth/session",
    response_model=DashboardAuthSessionResponse,
    summary="Check current dashboard authentication state",
)
def get_auth_session(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> DashboardAuthSessionResponse:
    """Return whether operator login is required and current cookie authentication status."""
    if not settings.is_dashboard_auth_enforced:
        return DashboardAuthSessionResponse(
            auth_required=False,
            authenticated=True,
            auth_mode="open_local_demo",
            username="local-demo",
            role="operator",
        )
    session_info = resolve_optional_session(request, settings)
    return DashboardAuthSessionResponse(
        auth_required=True,
        authenticated=session_info is not None,
        auth_mode="hmac_session_cookie",
        username=session_info["username"] if session_info is not None else None,
        role=session_info["role"] if session_info is not None else None,
    )


@router.post(
    "/auth/login",
    response_model=DashboardAuthSessionResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Invalid operator credentials"},
        403: {"model": ErrorResponse, "description": "Untrusted origin or CSRF check failed"},
        429: {"model": ErrorResponse, "description": "Too many failed login attempts"},
    },
    summary="Authenticate operator and set HttpOnly session cookie",
)
def login_operator(
    payload: DashboardLoginRequest,
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    _origin_ok: Annotated[None, Depends(require_trusted_origin)],
) -> DashboardAuthSessionResponse:
    """Validate operator credentials via constant-time check with lockout rate limiting."""
    if not settings.is_dashboard_auth_enforced:
        return DashboardAuthSessionResponse(
            auth_required=False,
            authenticated=True,
            auth_mode="open_local_demo",
            username="local-demo",
            role="operator",
        )
    enforce_login_rate_limit(request, username=payload.username, settings=settings)
    if not verify_operator_credentials(
        username=payload.username,
        password=payload.password,
        settings=settings,
    ):
        record_login_failure(request, username=payload.username, settings=settings)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid operator credentials",
        )
    clear_login_failures(request, username=payload.username)
    token = create_session_token(username=settings.dashboard_admin_username, settings=settings)
    csrf_token = generate_csrf_token()
    response.set_cookie(
        key=DASHBOARD_SESSION_COOKIE,
        value=token,
        max_age=settings.dashboard_session_ttl_seconds,
        httponly=True,
        samesite="strict",
        secure=settings.dashboard_cookie_secure,
        path="/",
    )
    response.set_cookie(
        key=DASHBOARD_CSRF_COOKIE,
        value=csrf_token,
        max_age=settings.dashboard_session_ttl_seconds,
        httponly=False,
        samesite="strict",
        secure=settings.dashboard_cookie_secure,
        path="/",
    )
    response.headers[CSRF_HEADER_NAME] = csrf_token
    return DashboardAuthSessionResponse(
        auth_required=True,
        authenticated=True,
        auth_mode="hmac_session_cookie",
        username=settings.dashboard_admin_username,
        role="operator",
    )


@router.post(
    "/auth/logout",
    response_model=DashboardAuthSessionResponse,
    responses={
        403: {"model": ErrorResponse, "description": "Untrusted origin or CSRF check failed"}
    },
    summary="Clear and revoke operator session cookie",
)
def logout_operator(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    redis_client: Annotated[Redis, Depends(get_redis_client)],
    _origin_ok: Annotated[None, Depends(require_trusted_origin)],
) -> DashboardAuthSessionResponse:
    """Revoke active session token server-side and expire session + CSRF cookies."""
    cookie_val = request.cookies.get(DASHBOARD_SESSION_COOKIE)
    revoke_session_token(cookie_val, settings=settings, redis_client=redis_client)
    response.delete_cookie(key=DASHBOARD_SESSION_COOKIE, path="/")
    response.delete_cookie(key=DASHBOARD_CSRF_COOKIE, path="/")
    if not settings.is_dashboard_auth_enforced:
        return DashboardAuthSessionResponse(
            auth_required=False,
            authenticated=True,
            auth_mode="open_local_demo",
            username="local-demo",
            role="operator",
        )
    return DashboardAuthSessionResponse(
        auth_required=True,
        authenticated=False,
        auth_mode="hmac_session_cookie",
    )


@router.get(
    "/overview",
    response_model=DashboardOverviewResponse,
    responses={401: {"model": ErrorResponse, "description": "Operator authentication required"}},
    summary="Get real-time dashboard overview KPIs, distributions, timeline, and recent findings",
)
def get_dashboard_overview(
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    service: Annotated[DashboardService, Depends(get_dashboard_service)],
) -> DashboardOverviewResponse:
    """Assemble overview dashboard metrics from real DB and Redis state."""
    return service.get_overview()


@router.get(
    "/evaluation-jobs",
    response_model=PaginatedDashboardJobsResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Operator authentication required"},
        422: {"model": ErrorResponse, "description": "Invalid filter parameters"},
    },
    summary="List paginated async evaluation jobs across all calls with filters",
)
def list_dashboard_evaluation_jobs(
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    service: Annotated[DashboardService, Depends(get_dashboard_service)],
    job_status: Annotated[EvaluationJobStatus | None, Query(alias="status")] = None,
    mode: Annotated[EvaluationMode | None, Query()] = None,
    call_id: Annotated[UUID | None, Query()] = None,
    date_from: Annotated[AwareDatetime | None, Query()] = None,
    date_to: Annotated[AwareDatetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedDashboardJobsResponse:
    """List global evaluation jobs with validated server-side filtering."""
    df: datetime | None = date_from
    dt: datetime | None = date_to
    return service.list_jobs(
        status=job_status,
        mode=mode,
        call_id=call_id,
        date_from=df,
        date_to=dt,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/evaluation-jobs/{job_id}",
    response_model=DashboardJobDetailResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Operator authentication required"},
        404: {"model": ErrorResponse, "description": "EvaluationJob not found"},
    },
    summary="Get rich evaluation job details separating dispatch attempts and evaluation state",
)
def get_dashboard_job_detail(
    job_id: UUID,
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    service: Annotated[DashboardService, Depends(get_dashboard_service)],
) -> DashboardJobDetailResponse:
    """Retrieve complete job lifecycle, outbox dispatch attempts, and evaluation summary."""
    return service.get_job_detail(job_id)


@router.get(
    "/violations",
    response_model=PaginatedDashboardViolationsResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Operator authentication required"},
        422: {"model": ErrorResponse, "description": "Invalid filter parameters"},
    },
    summary="List paginated minimized violation snippets across all calls",
)
def list_dashboard_violations(
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    service: Annotated[DashboardService, Depends(get_dashboard_service)],
    severity: Annotated[Severity | None, Query()] = None,
    policy_id: Annotated[UUID | None, Query()] = None,
    source: Annotated[FindingSource | None, Query()] = None,
    call_id: Annotated[UUID | None, Query()] = None,
    date_from: Annotated[AwareDatetime | None, Query()] = None,
    date_to: Annotated[AwareDatetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedDashboardViolationsResponse:
    """List data-minimized policy violations (evidence snippets only, never full transcripts)."""
    df: datetime | None = date_from
    dt: datetime | None = date_to
    return service.list_violations(
        severity=severity,
        policy_id=policy_id,
        source=source,
        call_id=call_id,
        date_from=df,
        date_to=dt,
        limit=limit,
        offset=offset,
    )
