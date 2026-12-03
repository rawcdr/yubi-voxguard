"""Shared API response schemas."""

from typing import Any

from pydantic import BaseModel

from voxguard.schemas.call import CallResponse


class ErrorResponse(BaseModel):
    """Standardized API error payload."""

    detail: str
    correlation_id: str | None = None
    errors: list[dict[str, Any]] | None = None


class PaginatedCallsResponse(BaseModel):
    """Paginated response wrapper for listing ingested calls."""

    items: list[CallResponse]
    total: int
    limit: int
    offset: int
