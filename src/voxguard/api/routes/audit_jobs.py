"""Versioned REST endpoints for audit job retrieval."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from voxguard.api.auth import require_dashboard_operator
from voxguard.api.dependencies import get_ingestion_service
from voxguard.schemas.call import AuditJobResponse
from voxguard.schemas.common import ErrorResponse
from voxguard.services.ingestion_service import CallIngestionService

router = APIRouter(prefix="/api/v1/audit-jobs", tags=["Audit Jobs"])


@router.get(
    "/{job_id}",
    response_model=AuditJobResponse,
    responses={404: {"model": ErrorResponse, "description": "AuditJob not found"}},
    summary="Get an audit job by ID",
)
def get_audit_job(
    job_id: UUID,
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    service: Annotated[CallIngestionService, Depends(get_ingestion_service)],
) -> AuditJobResponse:
    """Retrieve audit job status and timestamps by UUID."""
    job = service.get_audit_job(job_id)
    return AuditJobResponse.from_domain(job)
