"""Versioned REST endpoints for deterministic and hybrid call safety evaluation."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Response, status

from voxguard.api.auth import require_dashboard_operator, require_trusted_origin
from voxguard.api.dependencies import get_evaluation_service
from voxguard.domain.enums import EvaluationMode, Severity
from voxguard.schemas.common import ErrorResponse
from voxguard.schemas.policy import (
    CallEvaluationResponse,
    DeterministicSummaryResponse,
    EvaluateCallRequest,
    EvaluationResultResponse,
    PaginatedEvaluationsResponse,
    PaginatedViolationsResponse,
    SemanticSummaryResponse,
    ViolationResponse,
)
from voxguard.services.evaluation_service import EvaluationService

router = APIRouter(prefix="/api/v1", tags=["Evaluations & Violations"])


@router.post(
    "/calls/{call_id}/evaluate",
    response_model=CallEvaluationResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": CallEvaluationResponse, "description": "Idempotent evaluation replay"},
        404: {"model": ErrorResponse, "description": "Call or requested policy not found"},
        500: {"model": ErrorResponse, "description": "Evaluation or database failure"},
    },
    summary="Evaluate a voice call against active safety policies",
)
def evaluate_call(
    call_id: UUID,
    response: Response,
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    _origin_ok: Annotated[None, Depends(require_trusted_origin)],
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
    payload: Annotated[EvaluateCallRequest | None, Body()] = None,
) -> CallEvaluationResponse:
    """Run deterministic-only or combined deterministic+semantic evaluation idempotently."""
    policy_ids = payload.policy_ids if payload is not None else None
    mode = payload.mode if payload is not None else EvaluationMode.DETERMINISTIC_ONLY
    evaluation, violations, replayed = service.evaluate_call(
        call_id,
        policy_ids=policy_ids,
        mode=mode,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK

    return CallEvaluationResponse(
        evaluation=EvaluationResultResponse.from_domain(evaluation),
        violations=[ViolationResponse.from_domain(v) for v in violations],
        idempotent_replay=replayed,
        deterministic=DeterministicSummaryResponse(
            status=evaluation.deterministic_status,
            violation_count=evaluation.deterministic_violation_count,
        ),
        semantic=SemanticSummaryResponse(
            status=evaluation.semantic_status,
            violation_count=evaluation.semantic_violation_count,
            provider=evaluation.llm_provider,
            model=evaluation.llm_model,
            prompt_version=evaluation.prompt_version,
            error_category=evaluation.semantic_error_category,
        ),
        metadata={
            "engine_version": evaluation.engine_version,
            "policy_pack_version": evaluation.policy_pack_version,
            "evaluation_mode": evaluation.evaluation_mode.value,
        },
    )


@router.get(
    "/calls/{call_id}/violations",
    response_model=PaginatedViolationsResponse,
    responses={404: {"model": ErrorResponse, "description": "Call not found"}},
    summary="List policy violations detected for a call",
)
def list_call_violations(
    call_id: UUID,
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    severity: Annotated[Severity | None, Query()] = None,
    policy_id: Annotated[UUID | None, Query()] = None,
) -> PaginatedViolationsResponse:
    """Return paginated violations for a call."""
    violations, total = service.list_call_violations(
        call_id,
        limit=limit,
        offset=offset,
        severity=severity,
        policy_id=policy_id,
    )
    return PaginatedViolationsResponse(
        items=[ViolationResponse.from_domain(v) for v in violations],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/calls/{call_id}/evaluations",
    response_model=PaginatedEvaluationsResponse,
    responses={404: {"model": ErrorResponse, "description": "Call not found"}},
    summary="List safety evaluation runs for a call",
)
def list_call_evaluations(
    call_id: UUID,
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedEvaluationsResponse:
    """Return paginated evaluation history for a call."""
    evaluations, total = service.list_call_evaluations(call_id, limit=limit, offset=offset)
    return PaginatedEvaluationsResponse(
        items=[EvaluationResultResponse.from_domain(e) for e in evaluations],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/violations/{violation_id}",
    response_model=ViolationResponse,
    responses={404: {"model": ErrorResponse, "description": "Violation not found"}},
    summary="Get a single violation finding by ID",
)
def get_violation(
    violation_id: UUID,
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
) -> ViolationResponse:
    """Retrieve a single violation by UUID."""
    violation = service.get_violation(violation_id)
    return ViolationResponse.from_domain(violation)
