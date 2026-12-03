"""Transactional outbox dispatcher and broker publisher abstractions."""

import logging
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4

from voxguard.domain.enums import EvaluationJobStatus, OutboxEventStatus
from voxguard.domain.models import OutboxEvent, utc_now
from voxguard.repositories.evaluation_job_repository import EvaluationJobRepository

logger = logging.getLogger(__name__)


class JobPublisher(Protocol):
    """Protocol for publishing non-sensitive evaluation job references to a broker."""

    def publish_evaluation_job(
        self,
        *,
        job_id: UUID,
        correlation_id: str | None = None,
        eta: datetime | None = None,
    ) -> None:
        """Publish an evaluation job execution message cleanly."""
        ...


class CeleryJobPublisher:
    """Publishes non-sensitive evaluation job references via Celery/Redis."""

    def __init__(self, celery_app: Any, *, queue_name: str) -> None:
        self._celery_app = celery_app
        self._queue_name = queue_name

    def publish_evaluation_job(
        self,
        *,
        job_id: UUID,
        correlation_id: str | None = None,
        eta: datetime | None = None,
    ) -> None:
        """Send JSON-serialized job reference to Celery evaluation queue."""
        kwargs: dict[str, Any] = {
            "kwargs": {"job_id": str(job_id), "correlation_id": correlation_id},
            "queue": self._queue_name,
            "serializer": "json",
        }
        if eta is not None:
            kwargs["eta"] = eta
        self._celery_app.send_task("voxguard.evaluate_call_job", **kwargs)


def build_evaluation_job_outbox_event(
    *,
    job_id: UUID,
    correlation_id: str | None = None,
    available_at: datetime | None = None,
) -> OutboxEvent:
    """Construct a safe, secret-free OutboxEvent carrying only job reference metadata."""
    now = utc_now()
    return OutboxEvent(
        id=uuid4(),
        aggregate_type="evaluation_job",
        aggregate_id=job_id,
        event_type="evaluation_job.execute",
        payload={"job_id": str(job_id), "correlation_id": correlation_id},
        status=OutboxEventStatus.PENDING,
        attempt_count=0,
        available_at=available_at if available_at is not None else now,
        created_at=now,
        updated_at=now,
    )


class OutboxDispatcherService:
    """Publishes durable DB outbox events to Redis/Celery and recovers crashed worker jobs."""

    def __init__(
        self,
        *,
        job_repository: EvaluationJobRepository,
        publisher: JobPublisher,
        retry_base_seconds: float = 2.0,
        max_outbox_attempts: int = 10,
    ) -> None:
        self._job_repo = job_repository
        self._publisher = publisher
        self._retry_base_seconds = retry_base_seconds
        self._max_outbox_attempts = max_outbox_attempts

    def try_publish_event(self, event: OutboxEvent) -> bool:
        """Best-effort publication of a single OutboxEvent; keeps pending on broker failure."""
        job_id = UUID(str(event.payload.get("job_id", event.aggregate_id)))
        correlation_id_raw = event.payload.get("correlation_id")
        correlation_id = str(correlation_id_raw) if correlation_id_raw else None

        job = self._job_repo.get_job_by_id(job_id)
        if job is not None and job.status in (
            EvaluationJobStatus.COMPLETED,
            EvaluationJobStatus.CANCELLED,
            EvaluationJobStatus.FAILED,
            EvaluationJobStatus.RUNNING,
        ):
            self._job_repo.mark_outbox_published(event_id=event.id, published_at=utc_now())
            return True

        try:
            self._publisher.publish_evaluation_job(
                job_id=job_id,
                correlation_id=correlation_id,
            )
        except Exception as exc:
            now = utc_now()
            delay = min(60.0, self._retry_base_seconds * (2**event.attempt_count))
            outbox_status = self._job_repo.mark_outbox_retry(
                event_id=event.id,
                last_error=f"{type(exc).__name__}: broker publish failed",
                next_available_at=now + timedelta(seconds=delay),
                updated_at=now,
                max_outbox_attempts=self._max_outbox_attempts,
            )
            if outbox_status == OutboxEventStatus.FAILED:
                logger.error(
                    "Outbox dispatch exhausted; job transitioned to failed for safe replay",
                    extra={
                        "event": "outbox.exhausted",
                        "outbox_event_id": str(event.id),
                        "job_id": str(job_id),
                        "error_type": type(exc).__name__,
                    },
                )
            else:
                logger.warning(
                    "Outbox event publish deferred due to broker error",
                    extra={
                        "event": "outbox.publish_failed",
                        "outbox_event_id": str(event.id),
                        "job_id": str(job_id),
                        "error_type": type(exc).__name__,
                    },
                )
            return False

        self._job_repo.mark_outbox_published(event_id=event.id, published_at=utc_now())
        logger.info(
            "Outbox event dispatched",
            extra={
                "event": "outbox.published",
                "outbox_event_id": str(event.id),
                "job_id": str(job_id),
            },
        )
        return True

    def dispatch_pending_batch(self, *, limit: int = 50) -> tuple[int, int]:
        """Publish all due pending outbox events and return (published_count, deferred_count)."""
        pending = self._job_repo.fetch_pending_outbox_events(now=utc_now(), limit=limit)
        published = 0
        deferred = 0
        for event in pending:
            if self.try_publish_event(event):
                published += 1
            else:
                deferred += 1
        return published, deferred

    def recover_and_dispatch(self, *, limit: int = 50) -> dict[str, int]:
        """Recover expired running job leases and dispatch all due outbox events."""
        now = utc_now()
        requeued, exhausted = self._job_repo.recover_stale_running_jobs(
            now=now,
            retry_base_seconds=self._retry_base_seconds,
            build_retry_outbox=lambda row, next_retry_at: build_evaluation_job_outbox_event(
                job_id=row.id,
                correlation_id=row.correlation_id,
                available_at=next_retry_at,
            ),
        )
        published, deferred = self.dispatch_pending_batch(limit=limit)
        return {
            "recovered_retrying": requeued,
            "recovered_exhausted": exhausted,
            "outbox_published": published,
            "outbox_deferred": deferred,
        }
