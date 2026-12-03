"""Read-only database aggregation and filtered queries for the operations dashboard."""

from collections import defaultdict
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from voxguard.db.mappers import evaluation_job_orm_to_domain, outbox_event_orm_to_domain
from voxguard.db.models import (
    CallORM,
    EvaluationJobORM,
    EvaluationResultORM,
    OutboxEventORM,
    PolicyORM,
    ViolationORM,
)
from voxguard.domain.enums import (
    EvaluationJobStatus,
    EvaluationMode,
    FindingSource,
    Severity,
)
from voxguard.domain.models import EvaluationJob, OutboxEvent


class DashboardRepository:
    """Executes bounded, read-only SQL queries for operational dashboard views."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_totals_and_breakdowns(self) -> dict[str, Any]:
        """Compute global totals and group-by distributions directly from PostgreSQL/SQLite."""
        total_calls = int(
            self._session.execute(select(func.count()).select_from(CallORM)).scalar_one()
        )
        total_evaluations = int(
            self._session.execute(
                select(func.count()).select_from(EvaluationResultORM)
            ).scalar_one()
        )
        total_violations = int(
            self._session.execute(select(func.count()).select_from(ViolationORM)).scalar_one()
        )

        sev_rows = self._session.execute(
            select(ViolationORM.severity, func.count()).group_by(ViolationORM.severity)
        ).all()
        severity_counts = {sev.value: 0 for sev in Severity}
        for sev_val, cnt in sev_rows:
            severity_counts[str(sev_val)] = int(cnt)

        source_rows = self._session.execute(
            select(ViolationORM.source, func.count()).group_by(ViolationORM.source)
        ).all()
        source_counts = {src.value: 0 for src in FindingSource}
        for src_val, cnt in source_rows:
            source_counts[str(src_val)] = int(cnt)

        job_rows = self._session.execute(
            select(EvaluationJobORM.status, func.count()).group_by(EvaluationJobORM.status)
        ).all()
        job_counts = {st.value: 0 for st in EvaluationJobStatus}
        for st_val, cnt in job_rows:
            job_counts[str(st_val)] = int(cnt)

        outbox_rows = self._session.execute(
            select(OutboxEventORM.status, func.count()).group_by(OutboxEventORM.status)
        ).all()
        outbox_counts = {"pending": 0, "published": 0, "failed": 0}
        for ob_val, cnt in outbox_rows:
            outbox_counts[str(ob_val)] = int(cnt)

        return {
            "total_calls": total_calls,
            "total_evaluations": total_evaluations,
            "total_violations": total_violations,
            "severity_counts": severity_counts,
            "finding_source_counts": source_counts,
            "job_status_counts": job_counts,
            "outbox_status_counts": outbox_counts,
        }

    def get_activity_timeline(self, *, max_points: int = 24) -> list[dict[str, Any]]:
        """Aggregate hourly call/evaluation/violation counts from real persisted timestamps."""
        call_times = self._session.execute(
            select(CallORM.created_at).order_by(CallORM.created_at.desc()).limit(1000)
        ).scalars()
        eval_times = self._session.execute(
            select(EvaluationResultORM.created_at)
            .order_by(EvaluationResultORM.created_at.desc())
            .limit(1000)
        ).scalars()
        viol_times = self._session.execute(
            select(ViolationORM.timestamp).order_by(ViolationORM.timestamp.desc()).limit(1000)
        ).scalars()

        buckets: dict[str, dict[str, int]] = defaultdict(
            lambda: {"calls": 0, "evaluations": 0, "violations": 0}
        )
        for dt in call_times:
            key = dt.strftime("%Y-%m-%d %H:00")
            buckets[key]["calls"] += 1
        for dt in eval_times:
            key = dt.strftime("%Y-%m-%d %H:00")
            buckets[key]["evaluations"] += 1
        for dt in viol_times:
            key = dt.strftime("%Y-%m-%d %H:00")
            buckets[key]["violations"] += 1

        ordered = sorted(buckets.keys())[-max_points:]
        return [
            {
                "bucket": bucket,
                "calls": buckets[bucket]["calls"],
                "evaluations": buckets[bucket]["evaluations"],
                "violations": buckets[bucket]["violations"],
            }
            for bucket in ordered
        ]

    def list_jobs_filtered(
        self,
        *,
        status: EvaluationJobStatus | None = None,
        mode: EvaluationMode | None = None,
        call_id: UUID | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[EvaluationJob, str | None]], int]:
        """List global paginated evaluation jobs with safe filters and external_call_id."""
        filters = []
        if status is not None:
            filters.append(EvaluationJobORM.status == status.value)
        if mode is not None:
            filters.append(EvaluationJobORM.evaluation_mode == mode.value)
        if call_id is not None:
            filters.append(EvaluationJobORM.call_id == call_id)
        if date_from is not None:
            filters.append(EvaluationJobORM.created_at >= date_from)
        if date_to is not None:
            filters.append(EvaluationJobORM.created_at <= date_to)

        total = int(
            self._session.execute(
                select(func.count()).select_from(EvaluationJobORM).where(*filters)
            ).scalar_one()
        )
        rows = self._session.execute(
            select(EvaluationJobORM, CallORM.external_call_id)
            .join(CallORM, CallORM.id == EvaluationJobORM.call_id)
            .where(*filters)
            .order_by(EvaluationJobORM.created_at.desc(), EvaluationJobORM.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return [
            (evaluation_job_orm_to_domain(job_row), str(ext_id)) for job_row, ext_id in rows
        ], total

    def get_job_context(
        self, job_id: UUID
    ) -> tuple[EvaluationJob, str | None, list[OutboxEvent], EvaluationResultORM | None] | None:
        """Fetch an evaluation job alongside external_call_id, outbox attempts, and eval summary."""
        row = self._session.execute(
            select(EvaluationJobORM, CallORM.external_call_id)
            .join(CallORM, CallORM.id == EvaluationJobORM.call_id)
            .where(EvaluationJobORM.id == job_id)
        ).one_or_none()
        if row is None:
            return None
        job_orm, ext_call_id = row
        outbox_rows = (
            self._session.execute(
                select(OutboxEventORM)
                .where(
                    OutboxEventORM.aggregate_type == "evaluation_job",
                    OutboxEventORM.aggregate_id == job_id,
                )
                .order_by(OutboxEventORM.created_at.asc())
            )
            .scalars()
            .all()
        )
        eval_orm: EvaluationResultORM | None = None
        if job_orm.evaluation_id is not None:
            eval_orm = self._session.execute(
                select(EvaluationResultORM).where(EvaluationResultORM.id == job_orm.evaluation_id)
            ).scalar_one_or_none()
        return (
            evaluation_job_orm_to_domain(job_orm),
            str(ext_call_id),
            [outbox_event_orm_to_domain(ob) for ob in outbox_rows],
            eval_orm,
        )

    def list_violations_filtered(
        self,
        *,
        severity: Severity | None = None,
        policy_id: UUID | None = None,
        source: FindingSource | None = None,
        call_id: UUID | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[ViolationORM, str]], int]:
        """List global paginated violations joined with policy names (never full transcripts)."""
        filters = []
        if severity is not None:
            filters.append(ViolationORM.severity == severity.value)
        if policy_id is not None:
            filters.append(ViolationORM.policy_id == policy_id)
        if source is not None:
            filters.append(ViolationORM.source == source.value)
        if call_id is not None:
            filters.append(ViolationORM.call_id == call_id)
        if date_from is not None:
            filters.append(ViolationORM.timestamp >= date_from)
        if date_to is not None:
            filters.append(ViolationORM.timestamp <= date_to)

        total = int(
            self._session.execute(
                select(func.count()).select_from(ViolationORM).where(*filters)
            ).scalar_one()
        )
        rows = self._session.execute(
            select(ViolationORM, PolicyORM.name)
            .join(PolicyORM, PolicyORM.id == ViolationORM.policy_id)
            .where(*filters)
            .order_by(ViolationORM.timestamp.desc(), ViolationORM.id.asc())
            .offset(offset)
            .limit(limit)
        ).all()
        return [(v_row, str(policy_name)) for v_row, policy_name in rows], total
