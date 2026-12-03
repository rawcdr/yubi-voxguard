"""Repository for versioned configurable policies."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from voxguard.core.exceptions import (
    ConflictError,
    DatabaseOperationError,
    EntityNotFoundError,
)
from voxguard.db.mappers import policy_orm_to_domain
from voxguard.db.models import PolicyORM
from voxguard.domain.enums import PolicyCategory
from voxguard.domain.models import utc_now
from voxguard.domain.policy import PolicyDefinition


class PolicyRepository:
    """Manages versioned safety policies and registry seeding."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def seed_defaults(self, policies: Sequence[PolicyDefinition]) -> None:
        """Idempotently seed default policies when the registry is empty."""
        existing_pairs = set(self._session.execute(select(PolicyORM.name, PolicyORM.version)).all())
        to_insert = [
            PolicyORM(
                id=policy.id,
                name=policy.name,
                description=policy.description,
                category=policy.category.value,
                severity=policy.severity.value,
                enabled=policy.enabled,
                version=policy.version,
                rule_config=[rule.to_dict() for rule in policy.rules],
                created_at=policy.created_at,
                updated_at=policy.updated_at,
            )
            for policy in policies
            if (policy.name, policy.version) not in existing_pairs
        ]
        if not to_insert:
            return

        try:
            self._session.add_all(to_insert)
            self._session.commit()
        except IntegrityError:
            self._session.rollback()
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to seed default policies",
                details={"error_type": type(exc).__name__},
            ) from exc

    def create_policy(self, policy: PolicyDefinition) -> PolicyDefinition:
        """Persist a new policy or new policy version."""
        row = PolicyORM(
            id=policy.id,
            name=policy.name,
            description=policy.description,
            category=policy.category.value,
            severity=policy.severity.value,
            enabled=policy.enabled,
            version=policy.version,
            rule_config=[rule.to_dict() for rule in policy.rules],
            created_at=policy.created_at,
            updated_at=policy.updated_at,
        )
        try:
            self._session.add(row)
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                f"Policy '{policy.name}' version {policy.version} already exists",
                details={"name": policy.name, "version": policy.version},
            ) from exc
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to persist policy",
                details={"error_type": type(exc).__name__},
            ) from exc

        return policy_orm_to_domain(row)

    def set_enabled(self, policy_id: UUID, *, enabled: bool) -> PolicyDefinition:
        """Enable or disable a specific policy version."""
        row = self._session.execute(
            select(PolicyORM).where(PolicyORM.id == policy_id)
        ).scalar_one_or_none()
        if row is None:
            raise EntityNotFoundError(
                f"Policy {policy_id} not found",
                details={"policy_id": str(policy_id)},
            )
        row.enabled = enabled
        row.updated_at = utc_now()
        try:
            self._session.commit()
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to update policy state",
                details={"policy_id": str(policy_id), "error_type": type(exc).__name__},
            ) from exc
        return policy_orm_to_domain(row)

    def get_by_id(self, policy_id: UUID) -> PolicyDefinition | None:
        """Fetch a single PolicyDefinition by UUID."""
        row = self._session.execute(
            select(PolicyORM).where(PolicyORM.id == policy_id)
        ).scalar_one_or_none()
        if row is None:
            return None
        return policy_orm_to_domain(row)

    def list_policies(
        self,
        *,
        offset: int = 0,
        limit: int = 20,
        enabled: bool | None = None,
        category: PolicyCategory | None = None,
    ) -> tuple[list[PolicyDefinition], int]:
        """Return deterministically ordered paginated policies and total count."""
        filters: list[ColumnElement[bool]] = []
        if enabled is not None:
            filters.append(PolicyORM.enabled.is_(enabled))
        if category is not None:
            filters.append(PolicyORM.category == category.value)

        count_stmt = select(func.count()).select_from(PolicyORM)
        data_stmt = select(PolicyORM)
        if filters:
            count_stmt = count_stmt.where(*filters)
            data_stmt = data_stmt.where(*filters)

        total = int(self._session.execute(count_stmt).scalar_one())
        rows = (
            self._session.execute(
                data_stmt.order_by(PolicyORM.name.asc(), PolicyORM.version.desc())
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return [policy_orm_to_domain(row) for row in rows], total

    def list_active_for_evaluation(
        self,
        *,
        policy_ids: Sequence[UUID] | None = None,
    ) -> list[PolicyDefinition]:
        """Resolve enabled policies for evaluation (optionally filtered by policy_ids).

        When multiple versions of the same policy name are enabled and no explicit
        policy_ids filter is given, selects the highest enabled version per policy name.
        """
        if policy_ids:
            rows = (
                self._session.execute(
                    select(PolicyORM)
                    .where(PolicyORM.id.in_(policy_ids))
                    .order_by(PolicyORM.name.asc(), PolicyORM.version.desc())
                )
                .scalars()
                .all()
            )
            found_ids = {row.id for row in rows}
            missing = [str(pid) for pid in policy_ids if pid not in found_ids]
            if missing:
                raise EntityNotFoundError(
                    f"Requested policy_id(s) not found: {', '.join(missing)}",
                    details={"missing_policy_ids": missing},
                )
            return [policy_orm_to_domain(row) for row in rows if row.enabled]

        rows = (
            self._session.execute(
                select(PolicyORM)
                .where(PolicyORM.enabled.is_(True))
                .order_by(PolicyORM.name.asc(), PolicyORM.version.desc())
            )
            .scalars()
            .all()
        )
        latest_by_name: dict[str, PolicyDefinition] = {}
        for row in rows:
            if row.name not in latest_by_name:
                latest_by_name[row.name] = policy_orm_to_domain(row)
        return list(latest_by_name.values())
