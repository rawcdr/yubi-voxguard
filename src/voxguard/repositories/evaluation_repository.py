"""Transaction-safe repository for safety evaluations and violation findings."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from voxguard.core.exceptions import ConflictError, DatabaseOperationError
from voxguard.db.mappers import evaluation_orm_to_domain, violation_orm_to_domain
from voxguard.db.models import EvaluationResultORM, ViolationORM
from voxguard.domain.enums import Severity
from voxguard.domain.models import EvaluationResult, Violation


class EvaluationRepository:
    """Repository persisting deterministic EvaluationResult and Violation bundles."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_idempotency_key(
        self,
        *,
        call_id: UUID,
        idempotency_key: str,
    ) -> tuple[EvaluationResult, list[Violation]] | None:
        """Fetch an existing evaluation and its violations for idempotent replay."""
        eval_row = self._session.execute(
            select(EvaluationResultORM).where(
                EvaluationResultORM.call_id == call_id,
                EvaluationResultORM.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if eval_row is None:
            return None

        violation_rows = (
            self._session.execute(
                select(ViolationORM)
                .where(ViolationORM.evaluation_id == eval_row.id)
                .order_by(ViolationORM.timestamp.asc(), ViolationORM.id.asc())
            )
            .scalars()
            .all()
        )
        return evaluation_orm_to_domain(eval_row), [
            violation_orm_to_domain(v) for v in violation_rows
        ]

    def save_evaluation_bundle(
        self,
        *,
        evaluation: EvaluationResult,
        violations: Sequence[Violation],
    ) -> tuple[EvaluationResult, list[Violation]]:
        """Atomically persist an EvaluationResult and its deduplicated Violation rows."""
        eval_orm = EvaluationResultORM(
            id=evaluation.id,
            call_id=evaluation.call_id,
            status=evaluation.status.value,
            score=evaluation.score,
            confidence=evaluation.confidence,
            engine_version=evaluation.engine_version,
            policy_pack_version=evaluation.policy_pack_version,
            evaluated_policy_count=evaluation.evaluated_policy_count,
            violation_count=len(violations),
            evaluation_mode=evaluation.evaluation_mode.value,
            deterministic_status=evaluation.deterministic_status.value,
            semantic_status=evaluation.semantic_status.value,
            deterministic_violation_count=evaluation.deterministic_violation_count,
            semantic_violation_count=evaluation.semantic_violation_count,
            llm_provider=evaluation.llm_provider,
            llm_model=evaluation.llm_model,
            prompt_version=evaluation.prompt_version,
            semantic_error_category=evaluation.semantic_error_category,
            idempotency_key=evaluation.idempotency_key,
            error=evaluation.error,
            created_at=evaluation.created_at,
        )
        violation_orms = [
            ViolationORM(
                id=v.id,
                call_id=v.call_id,
                evaluation_id=evaluation.id,
                policy_id=v.policy_id,
                policy_version=v.policy_version,
                rule_id=v.rule_id,
                source=v.source.value,
                turn_id=v.turn_id,
                char_start=v.char_start,
                char_end=v.char_end,
                severity=v.severity.value,
                evidence=v.evidence,
                reasoning_summary=v.reasoning_summary,
                confidence=v.confidence,
                recommended_action=v.recommended_action,
                fingerprint=v.fingerprint,
                timestamp=v.timestamp,
            )
            for v in violations
        ]

        try:
            self._session.add(eval_orm)
            self._session.add_all(violation_orms)
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                "Evaluation conflicted with an existing evaluation or violation fingerprint",
                details={"call_id": str(evaluation.call_id)},
            ) from exc
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise DatabaseOperationError(
                "Failed to persist evaluation bundle",
                details={"call_id": str(evaluation.call_id), "error_type": type(exc).__name__},
            ) from exc

        return evaluation_orm_to_domain(eval_orm), [
            violation_orm_to_domain(row) for row in violation_orms
        ]

    def list_evaluations_by_call(
        self,
        call_id: UUID,
        *,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[EvaluationResult], int]:
        """List historical and current evaluation results for a call."""
        count_stmt = (
            select(func.count())
            .select_from(EvaluationResultORM)
            .where(EvaluationResultORM.call_id == call_id)
        )
        total = int(self._session.execute(count_stmt).scalar_one())
        rows = (
            self._session.execute(
                select(EvaluationResultORM)
                .where(EvaluationResultORM.call_id == call_id)
                .order_by(EvaluationResultORM.created_at.desc(), EvaluationResultORM.id.desc())
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return [evaluation_orm_to_domain(row) for row in rows], total

    def list_violations_by_call(
        self,
        call_id: UUID,
        *,
        offset: int = 0,
        limit: int = 20,
        severity: Severity | None = None,
        policy_id: UUID | None = None,
    ) -> tuple[list[Violation], int]:
        """List paginated violations for a call with optional severity/policy filters."""
        filters = [ViolationORM.call_id == call_id]
        if severity is not None:
            filters.append(ViolationORM.severity == severity.value)
        if policy_id is not None:
            filters.append(ViolationORM.policy_id == policy_id)

        total = int(
            self._session.execute(
                select(func.count()).select_from(ViolationORM).where(*filters)
            ).scalar_one()
        )
        rows = (
            self._session.execute(
                select(ViolationORM)
                .where(*filters)
                .order_by(ViolationORM.timestamp.desc(), ViolationORM.id.asc())
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return [violation_orm_to_domain(row) for row in rows], total

    def get_violation_by_id(self, violation_id: UUID) -> Violation | None:
        """Fetch a single Violation by UUID."""
        row = self._session.execute(
            select(ViolationORM).where(ViolationORM.id == violation_id)
        ).scalar_one_or_none()
        if row is None:
            return None
        return violation_orm_to_domain(row)

    def count_consecutive_semantic_failures(
        self,
        *,
        call_id: UUID,
        policy_pack_version: str,
    ) -> int:
        """Count most recent consecutive semantic failures for a call and policy pack."""
        rows = (
            self._session.execute(
                select(EvaluationResultORM.semantic_status)
                .where(
                    EvaluationResultORM.call_id == call_id,
                    EvaluationResultORM.policy_pack_version == policy_pack_version,
                    EvaluationResultORM.evaluation_mode == "combined",
                )
                .order_by(EvaluationResultORM.created_at.desc(), EvaluationResultORM.id.desc())
                .limit(20)
            )
            .scalars()
            .all()
        )
        streak = 0
        for status_val in rows:
            if status_val == "failed":
                streak += 1
            else:
                break
        return streak

    def get_evaluation_counts_by_status_mode(self) -> dict[tuple[str, str], int]:
        """Return aggregated evaluation counts grouped by (status, evaluation_mode)."""
        rows = self._session.execute(
            select(
                EvaluationResultORM.status,
                EvaluationResultORM.evaluation_mode,
                func.count(),
            ).group_by(EvaluationResultORM.status, EvaluationResultORM.evaluation_mode)
        ).all()
        return {(str(status_val), str(mode_val)): int(cnt) for status_val, mode_val, cnt in rows}

    def get_semantic_failure_counts_by_category(self) -> dict[str, int]:
        """Return counts of semantic failures grouped by bounded error category."""
        rows = self._session.execute(
            select(
                EvaluationResultORM.semantic_error_category,
                func.count(),
            )
            .where(
                EvaluationResultORM.semantic_status == "failed",
                EvaluationResultORM.semantic_error_category.is_not(None),
            )
            .group_by(EvaluationResultORM.semantic_error_category)
        ).all()
        return {str(cat): int(cnt) for cat, cnt in rows if cat is not None}
