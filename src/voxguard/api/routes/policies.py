"""Versioned REST endpoints for inspecting configurable safety policies."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from voxguard.api.auth import require_dashboard_operator
from voxguard.api.dependencies import get_policy_repository
from voxguard.core.exceptions import EntityNotFoundError
from voxguard.domain.enums import PolicyCategory
from voxguard.policy import load_default_policy_pack
from voxguard.repositories.policy_repository import PolicyRepository
from voxguard.schemas.common import ErrorResponse
from voxguard.schemas.policy import PaginatedPoliciesResponse, PolicyResponse

router = APIRouter(prefix="/api/v1/policies", tags=["Policies"])


@router.get(
    "",
    response_model=PaginatedPoliciesResponse,
    summary="List configured safety policies",
)
def list_policies(
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    repo: Annotated[PolicyRepository, Depends(get_policy_repository)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    enabled: Annotated[bool | None, Query()] = None,
    category: Annotated[PolicyCategory | None, Query()] = None,
) -> PaginatedPoliciesResponse:
    """List paginated policies from the registry."""
    repo.seed_defaults(load_default_policy_pack())
    policies, total = repo.list_policies(
        offset=offset,
        limit=limit,
        enabled=enabled,
        category=category,
    )
    return PaginatedPoliciesResponse(
        items=[PolicyResponse.from_domain(p) for p in policies],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{policy_id}",
    response_model=PolicyResponse,
    responses={404: {"model": ErrorResponse, "description": "Policy not found"}},
    summary="Get a single policy by ID",
)
def get_policy(
    policy_id: UUID,
    _operator: Annotated[dict[str, str], Depends(require_dashboard_operator)],
    repo: Annotated[PolicyRepository, Depends(get_policy_repository)],
) -> PolicyResponse:
    """Retrieve a single policy definition and its rules by UUID."""
    repo.seed_defaults(load_default_policy_pack())
    policy = repo.get_by_id(policy_id)
    if policy is None:
        raise EntityNotFoundError(
            f"Policy {policy_id} not found",
            details={"policy_id": str(policy_id)},
        )
    return PolicyResponse.from_domain(policy)
