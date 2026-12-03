"""Versioned REST endpoints for deterministic call safety evaluation and violations."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Response, status

from voxguard.api.dependencies import get_evaluation_service
from voxguard.domain.enums import Severity
from voxguard.schemas.common import ErrorResponse
from voxguard.schemas.policy import (
    CallEvaluationResponse,
    EvaluateCallRequest,
    EvaluationResultResponse,
    PaginatedEvaluationsResponse,
    PaginatedViolationsResponse,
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
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
    payload: Annotated[EvaluateCallRequest | None, Body()] = None,
) -> CallEvaluationResponse:
    """Run deterministic policy rules against a call idempotently."""
    policy_ids = payload.policy_ids if payload is not None else None
    evaluation, violations, replayed = service.evaluate_call(call_id, policy_ids=policy_ids)
    if replayed:
        response.status_code = status.HTTP_200_OK

    return CallEvaluationResponse(
        evaluation=EvaluationResultResponse.from_domain(evaluation),
        violations=[ViolationResponse.from_domain(v) for v in violations],
        idempotent_replay=replayed,
        metadata={
            "engine_version": evaluation.engine_version,
            "policy_pack_version": evaluation.policy_pack_version,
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
    service: Annotated[EvaluationService, Depends(get_evaluation_service)],
) -> ViolationResponse:
    """Retrieve a single violation by UUID."""
    violation = service.get_violation(violation_id)
    return ViolationResponse.from_domain(violation)
