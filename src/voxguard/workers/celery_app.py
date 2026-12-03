"""Celery application factory configured for JSON-only Redis task execution."""

from celery import Celery

from voxguard.core.config import Settings, get_settings


def create_celery_app(settings: Settings | None = None) -> Celery:
    """Create a hardened Celery instance backed by Redis with safe JSON serialization."""
    resolved = settings if settings is not None else get_settings()
    app = Celery("voxguard")
    app.conf.update(
        broker_url=resolved.effective_celery_broker_url,
        result_backend=None,  # PostgreSQL/SQLAlchemy is authoritative for job state.
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        task_default_queue=resolved.evaluation_queue_name,
        task_routes={
            "voxguard.evaluate_call_job": {"queue": resolved.evaluation_queue_name},
            "voxguard.dispatch_outbox_and_recover": {"queue": resolved.evaluation_queue_name},
            "voxguard.worker_heartbeat": {"queue": resolved.evaluation_queue_name},
        },
        worker_concurrency=resolved.celery_worker_concurrency,
        worker_prefetch_multiplier=1,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        task_ignore_result=True,
        task_soft_time_limit=resolved.celery_task_soft_time_limit_seconds,
        task_time_limit=resolved.celery_task_time_limit_seconds,
        broker_connection_retry_on_startup=True,
        broker_transport_options={
            "socket_timeout": resolved.redis_socket_timeout_seconds,
            "socket_connect_timeout": resolved.redis_connect_timeout_seconds,
        },
        beat_schedule={
            "dispatch-outbox-and-recover": {
                "task": "voxguard.dispatch_outbox_and_recover",
                "schedule": resolved.outbox_poll_interval_seconds,
            },
            "publish-worker-heartbeat": {
                "task": "voxguard.worker_heartbeat",
                "schedule": max(5.0, resolved.worker_heartbeat_ttl_seconds / 3.0),
            },
        },
        imports=("voxguard.workers.tasks",),
    )
    return app


celery_app = create_celery_app()
