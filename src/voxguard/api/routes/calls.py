"""Versioned REST endpoints for call ingestion and retrieval."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status

from voxguard.api.dependencies import get_ingestion_service
from voxguard.domain.enums import CallStatus
from voxguard.schemas.call import (
    AuditJobResponse,
    CallIngestRequest,
    CallIngestResponse,
    CallResponse,
    CallTurnsResponse,
    TurnResponse,
)
from voxguard.schemas.common import ErrorResponse, PaginatedCallsResponse
from voxguard.services.ingestion_service import CallIngestionService

router = APIRouter(prefix="/api/v1/calls", tags=["Calls"])


@router.post(
    "",
    response_model=CallIngestResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": CallIngestResponse, "description": "Idempotent replay of existing call"},
        409: {"model": ErrorResponse, "description": "Conflicting payload for external_call_id"},
        422: {"model": ErrorResponse, "description": "Validation or invariant failure"},
    },
    summary="Ingest a structured voice call conversation",
)
def ingest_call(
    payload: CallIngestRequest,
    response: Response,
    service: Annotated[CallIngestionService, Depends(get_ingestion_service)],
) -> CallIngestResponse:
    """Ingest call metadata and ordered turns idempotently."""
    call, audit_job, replayed = service.ingest_call(payload)
    if replayed:
        response.status_code = status.HTTP_200_OK

    return CallIngestResponse(
        call=CallResponse.from_domain(call),
        audit_job=AuditJobResponse.from_domain(audit_job),
        idempotent_replay=replayed,
    )


@router.get(
    "",
    response_model=PaginatedCallsResponse,
    summary="List ingested voice calls",
)
def list_calls(
    service: Annotated[CallIngestionService, Depends(get_ingestion_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    call_status: Annotated[CallStatus | None, Query(alias="status")] = None,
) -> PaginatedCallsResponse:
    """Return paginated list of calls ordered deterministically."""
    calls, total = service.list_calls(limit=limit, offset=offset, status=call_status)
    return PaginatedCallsResponse(
        items=[CallResponse.from_domain(call) for call in calls],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{call_id}",
    response_model=CallResponse,
    responses={404: {"model": ErrorResponse, "description": "Call not found"}},
    summary="Get a single call by ID",
)
def get_call(
    call_id: UUID,
    service: Annotated[CallIngestionService, Depends(get_ingestion_service)],
) -> CallResponse:
    """Retrieve call metadata by internal UUID."""
    call = service.get_call(call_id)
    return CallResponse.from_domain(call)


@router.get(
    "/{call_id}/turns",
    response_model=CallTurnsResponse,
    responses={404: {"model": ErrorResponse, "description": "Call not found"}},
    summary="Get ordered conversation turns for a call",
)
def get_call_turns(
    call_id: UUID,
    service: Annotated[CallIngestionService, Depends(get_ingestion_service)],
) -> CallTurnsResponse:
    """Retrieve deterministically ordered turns belonging to a call."""
    call, turns = service.get_call_turns(call_id)
    return CallTurnsResponse(
        call_id=call.id,
        external_call_id=call.external_call_id,
        turns=[TurnResponse.from_domain(turn) for turn in turns],
        total=len(turns),
    )
