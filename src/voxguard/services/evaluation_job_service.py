"""Application services for async evaluation job submission and worker execution."""

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from voxguard.core.exceptions import (
    ConflictError,
    DatabaseOperationError,
    EntityNotFoundError,
)
from voxguard.core.metrics import MetricsRegistry, get_metrics_registry
from voxguard.domain.enums import (
    EvaluationJobStatus,
    EvaluationMode,
    SemanticEvaluationStatus,
)
from voxguard.domain.models import EvaluationJob, utc_now
from voxguard.policy import load_default_policy_pack
from voxguard.repositories.call_repository import CallRepository
from voxguard.repositories.evaluation_job_repository import EvaluationJobRepository
from voxguard.repositories.policy_repository import PolicyRepository
from voxguard.services.evaluation_service import EvaluationService
from voxguard.workers.dispatcher import (
    OutboxDispatcherService,
    build_evaluation_job_outbox_event,
)

logger = logging.getLogger(__name__)

RETRYABLE_ERROR_CATEGORIES: frozenset[str] = frozenset(
    {
        "timeout",
        "rate_limited",
        "upstream_unavailable",
        "transient_db_error",
    }
)


@dataclass(frozen=True, slots=True)
class JobExecutionOutcome:
    """Result summary returned by EvaluationJobWorkerService.execute_job."""

    job: EvaluationJob | None
    outcome: str  # completed | retrying | failed | skipped
    evaluation_id: UUID | None = None
    duration_seconds: float = 0.0


class EvaluationJobService:
    """Coordinates durable async evaluation job creation, query, and safe manual retries."""

    def __init__(
        self,
        *,
        call_repository: CallRepository,
        policy_repository: PolicyRepository,
        job_repository: EvaluationJobRepository,
        dispatcher: OutboxDispatcherService | None = None,
        default_max_attempts: int = 3,
    ) -> None:
        self._call_repo = call_repository
        self._policy_repo = policy_repository
        self._job_repo = job_repository
        self._dispatcher = dispatcher
        self._default_max_attempts = default_max_attempts

    def submit_job(
        self,
        call_id: UUID,
        *,
        mode: EvaluationMode = EvaluationMode.COMBINED,
        policy_ids: Sequence[UUID] | None = None,
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
    ) -> tuple[EvaluationJob, bool]:
        """Create a durable EvaluationJob + OutboxEvent atomically, then best-effort dispatch.

        Returns (evaluation_job, idempotent_replay).
        """
        if self._call_repo.get_by_id(call_id) is None:
            raise EntityNotFoundError(
                f"Call {call_id} not found",
                details={"call_id": str(call_id)},
            )

        if policy_ids:
            self._policy_repo.seed_defaults(load_default_policy_pack())
            self._policy_repo.list_active_for_evaluation(policy_ids=policy_ids)

        normalized_key = idempotency_key.strip() if idempotency_key else None
        if normalized_key:
            existing = self._job_repo.get_job_by_idempotency_key(
                call_id=call_id,
                idempotency_key=normalized_key,
            )
            if existing is not None:
                return existing, True

        now = utc_now()
        job_id = uuid4()
        job = EvaluationJob(
            id=job_id,
            call_id=call_id,
            evaluation_mode=mode,
            policy_ids=tuple(policy_ids) if policy_ids else None,
            status=EvaluationJobStatus.QUEUED,
            attempt_count=0,
            max_attempts=self._default_max_attempts,
            correlation_id=correlation_id,
            idempotency_key=normalized_key,
            created_at=now,
            updated_at=now,
        )
        outbox_event = build_evaluation_job_outbox_event(
            job_id=job_id,
            correlation_id=correlation_id,
            available_at=now,
        )

        try:
            persisted_job, persisted_event = self._job_repo.create_job_with_outbox(
                job=job,
                outbox_event=outbox_event,
            )
        except ConflictError:
            if normalized_key:
                winner = self._job_repo.get_job_by_idempotency_key(
                    call_id=call_id,
                    idempotency_key=normalized_key,
                )
                if winner is not None:
                    return winner, True
            raise

        logger.info(
            "Async evaluation job persisted",
            extra={
                "event": "evaluation_job.created",
                "job_id": str(persisted_job.id),
                "call_id": str(call_id),
                "evaluation_mode": persisted_job.evaluation_mode.value,
                "status": persisted_job.status.value,
            },
        )

        if self._dispatcher is not None and self._dispatcher.try_publish_event(persisted_event):
            refreshed = self._job_repo.get_job_by_id(persisted_job.id)
            if refreshed is not None:
                persisted_job = refreshed

        return persisted_job, False

    def get_job(self, job_id: UUID) -> EvaluationJob:
        """Retrieve a single EvaluationJob by UUID."""
        job = self._job_repo.get_job_by_id(job_id)
        if job is None:
            raise EntityNotFoundError(
                f"EvaluationJob {job_id} not found",
                details={"job_id": str(job_id)},
            )
        return job

    def list_call_jobs(
        self,
        call_id: UUID,
        *,
        status: EvaluationJobStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[EvaluationJob], int]:
        """List async evaluation jobs for a verified existing call."""
        if self._call_repo.get_by_id(call_id) is None:
            raise EntityNotFoundError(
                f"Call {call_id} not found",
                details={"call_id": str(call_id)},
            )
        return self._job_repo.list_jobs_by_call(
            call_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    def retry_failed_job(
        self,
        job_id: UUID,
        *,
        correlation_id: str | None = None,
    ) -> EvaluationJob:
        """Safely re-queue an eligible FAILED job for fresh background execution."""
        now = utc_now()
        existing = self.get_job(job_id)
        outbox_event = build_evaluation_job_outbox_event(
            job_id=job_id,
            correlation_id=correlation_id or existing.correlation_id,
            available_at=now,
        )
        retried = self._job_repo.manual_retry_failed_job(
            job_id=job_id,
            outbox_event=outbox_event,
            now=now,
        )
        logger.info(
            "Failed evaluation job manually re-queued",
            extra={
                "event": "evaluation_job.manual_retry",
                "job_id": str(job_id),
                "call_id": str(retried.call_id),
                "attempt_count": retried.attempt_count,
                "max_attempts": retried.max_attempts,
            },
        )
        if self._dispatcher is not None and self._dispatcher.try_publish_event(outbox_event):
            refreshed = self._job_repo.get_job_by_id(job_id)
            if refreshed is not None:
                return refreshed
        return retried


class EvaluationJobWorkerService:
    """Executes claimed async evaluation jobs cleanly, enforcing retries & failure isolation."""

    def __init__(
        self,
        *,
        job_repository: EvaluationJobRepository,
        evaluation_service: EvaluationService,
        retry_base_seconds: float = 2.0,
        metrics: MetricsRegistry | None = None,
    ) -> None:
        self._job_repo = job_repository
        self._eval_svc = evaluation_service
        self._retry_base_seconds = retry_base_seconds
        self._metrics = metrics if metrics is not None else get_metrics_registry()

    def execute_job(
        self,
        job_id: UUID,
        *,
        worker_id: str,
        lease_seconds: int = 180,
    ) -> JobExecutionOutcome:
        """Claim and execute an evaluation job safely under at-least-once delivery."""
        started = time.perf_counter()
        claimed = self._job_repo.claim_job_for_execution(
            job_id=job_id,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            now=utc_now(),
        )
        if claimed is None:
            existing = self._job_repo.get_job_by_id(job_id)
            logger.info(
                "Skipped already-claimed or terminal evaluation job",
                extra={
                    "event": "evaluation_job.skipped",
                    "job_id": str(job_id),
                    "worker_id": worker_id,
                    "current_status": existing.status.value if existing else "missing",
                },
            )
            return JobExecutionOutcome(job=existing, outcome="skipped")

        try:
            eval_start = time.perf_counter()
            evaluation, _violations, _replayed = self._eval_svc.evaluate_call(
                claimed.call_id,
                policy_ids=claimed.policy_ids,
                mode=claimed.evaluation_mode,
            )
            self._metrics.record_evaluation_duration(time.perf_counter() - eval_start)
        except EntityNotFoundError as exc:
            failed = self._job_repo.fail_job(
                job_id=claimed.id,
                worker_id=worker_id,
                error_category="entity_not_found",
                error_message=exc.message,
                completed_at=utc_now(),
            )
            self._metrics.record_job_execution_duration(time.perf_counter() - started)
            return JobExecutionOutcome(job=failed, outcome="failed", duration_seconds=0.0)
        except DatabaseOperationError:
            return self._handle_transient_exception(
                claimed=claimed,
                worker_id=worker_id,
                error_category="transient_db_error",
                error_message="Database error while evaluating call",
                started_perf=started,
            )
        except Exception as exc:
            return self._handle_permanent_exception(
                claimed=claimed,
                worker_id=worker_id,
                error_category="unexpected_worker_error",
                error_message=f"{type(exc).__name__}: worker execution aborted",
                started_perf=started,
            )

        duration_s = time.perf_counter() - started
        self._metrics.record_job_execution_duration(duration_s)

        if evaluation.semantic_status == SemanticEvaluationStatus.FAILED:
            err_cat = evaluation.semantic_error_category or "semantic_failed"
            self._metrics.record_llm_failure(err_cat)
            safe_msg = evaluation.error or f"Semantic evaluation failed ({err_cat})"

            if (
                err_cat in RETRYABLE_ERROR_CATEGORIES
                and claimed.attempt_count < claimed.max_attempts
            ):
                now = utc_now()
                delay = self._retry_base_seconds * (2 ** max(0, claimed.attempt_count - 1))
                next_retry_at = now + timedelta(seconds=delay)
                retry_outbox = build_evaluation_job_outbox_event(
                    job_id=claimed.id,
                    correlation_id=claimed.correlation_id,
                    available_at=next_retry_at,
                )
                retrying_job = self._job_repo.schedule_job_retry(
                    job_id=claimed.id,
                    worker_id=worker_id,
                    error_category=err_cat,
                    error_message=safe_msg,
                    next_retry_at=next_retry_at,
                    now=now,
                    evaluation_id=evaluation.id,
                    outbox_event=retry_outbox,
                )
                self._metrics.record_retry()
                logger.warning(
                    "Evaluation job scheduled for retry; deterministic findings preserved",
                    extra={
                        "event": "evaluation_job.retrying",
                        "job_id": str(claimed.id),
                        "call_id": str(claimed.call_id),
                        "evaluation_id": str(evaluation.id),
                        "attempt_count": claimed.attempt_count,
                        "max_attempts": claimed.max_attempts,
                        "error_category": err_cat,
                    },
                )
                return JobExecutionOutcome(
                    job=retrying_job,
                    outcome="retrying",
                    evaluation_id=evaluation.id,
                    duration_seconds=duration_s,
                )

            final_category = (
                "retry_exhausted"
                if err_cat in RETRYABLE_ERROR_CATEGORIES
                and claimed.attempt_count >= claimed.max_attempts
                else err_cat
            )
            failed_job = self._job_repo.fail_job(
                job_id=claimed.id,
                worker_id=worker_id,
                error_category=final_category,
                error_message=safe_msg,
                completed_at=utc_now(),
                evaluation_id=evaluation.id,
            )
            logger.error(
                "Evaluation job failed; deterministic findings preserved",
                extra={
                    "event": "evaluation_job.failed",
                    "job_id": str(claimed.id),
                    "call_id": str(claimed.call_id),
                    "evaluation_id": str(evaluation.id),
                    "attempt_count": claimed.attempt_count,
                    "error_category": final_category,
                },
            )
            return JobExecutionOutcome(
                job=failed_job,
                outcome="failed",
                evaluation_id=evaluation.id,
                duration_seconds=duration_s,
            )

        completed_job = self._job_repo.complete_job(
            job_id=claimed.id,
            worker_id=worker_id,
            evaluation_id=evaluation.id,
            completed_at=utc_now(),
        )
        logger.info(
            "Evaluation job completed",
            extra={
                "event": "evaluation_job.completed",
                "job_id": str(claimed.id),
                "call_id": str(claimed.call_id),
                "evaluation_id": str(evaluation.id),
                "attempt_count": claimed.attempt_count,
                "duration_ms": round(duration_s * 1000.0, 2),
            },
        )
        return JobExecutionOutcome(
            job=completed_job,
            outcome="completed",
            evaluation_id=evaluation.id,
            duration_seconds=duration_s,
        )

    def _handle_transient_exception(
        self,
        *,
        claimed: EvaluationJob,
        worker_id: str,
        error_category: str,
        error_message: str,
        started_perf: float,
    ) -> JobExecutionOutcome:
        duration_s = time.perf_counter() - started_perf
        self._metrics.record_job_execution_duration(duration_s)
        if claimed.attempt_count < claimed.max_attempts:
            now = utc_now()
            delay = self._retry_base_seconds * (2 ** max(0, claimed.attempt_count - 1))
            next_retry_at = now + timedelta(seconds=delay)
            retry_outbox = build_evaluation_job_outbox_event(
                job_id=claimed.id,
                correlation_id=claimed.correlation_id,
                available_at=next_retry_at,
            )
            retrying = self._job_repo.schedule_job_retry(
                job_id=claimed.id,
                worker_id=worker_id,
                error_category=error_category,
                error_message=error_message,
                next_retry_at=next_retry_at,
                now=now,
                evaluation_id=claimed.evaluation_id,
                outbox_event=retry_outbox,
            )
            self._metrics.record_retry()
            return JobExecutionOutcome(
                job=retrying, outcome="retrying", duration_seconds=duration_s
            )

        failed = self._job_repo.fail_job(
            job_id=claimed.id,
            worker_id=worker_id,
            error_category="retry_exhausted",
            error_message=error_message,
            completed_at=utc_now(),
            evaluation_id=claimed.evaluation_id,
        )
        return JobExecutionOutcome(job=failed, outcome="failed", duration_seconds=duration_s)

    def _handle_permanent_exception(
        self,
        *,
        claimed: EvaluationJob,
        worker_id: str,
        error_category: str,
        error_message: str,
        started_perf: float,
    ) -> JobExecutionOutcome:
        duration_s = time.perf_counter() - started_perf
        self._metrics.record_job_execution_duration(duration_s)
        failed = self._job_repo.fail_job(
            job_id=claimed.id,
            worker_id=worker_id,
            error_category=error_category,
            error_message=error_message,
            completed_at=utc_now(),
            evaluation_id=claimed.evaluation_id,
        )
        return JobExecutionOutcome(job=failed, outcome="failed", duration_seconds=duration_s)
