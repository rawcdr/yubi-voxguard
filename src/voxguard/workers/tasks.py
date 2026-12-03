"""Celery task definitions and worker resource lifecycle."""

import logging
import os
import socket
from typing import Any
from uuid import UUID

from celery.signals import (
    worker_process_init,
    worker_process_shutdown,
    worker_ready,
    worker_shutdown,
)
from redis import Redis
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from voxguard.core.config import Settings, get_settings
from voxguard.core.logging import (
    configure_logging,
    reset_correlation_id,
    set_correlation_id,
)
from voxguard.db.session import create_db_engine, create_session_factory
from voxguard.llm import GroqLLMJudgeProvider
from voxguard.repositories.call_repository import CallRepository
from voxguard.repositories.evaluation_job_repository import EvaluationJobRepository
from voxguard.repositories.evaluation_repository import EvaluationRepository
from voxguard.repositories.policy_repository import PolicyRepository
from voxguard.services.evaluation_job_service import EvaluationJobWorkerService
from voxguard.services.evaluation_service import EvaluationService
from voxguard.workers.celery_app import celery_app
from voxguard.workers.dispatcher import CeleryJobPublisher, OutboxDispatcherService
from voxguard.workers.redis_infra import create_redis_client, record_worker_heartbeat

logger = logging.getLogger(__name__)

_WORKER_ENGINE: Engine | None = None
_WORKER_SESSION_FACTORY: sessionmaker[Session] | None = None
_WORKER_REDIS: Redis | None = None


def _get_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _ensure_worker_resources(
    settings: Settings | None = None,
) -> tuple[Settings, sessionmaker[Session], Redis]:
    global _WORKER_ENGINE, _WORKER_SESSION_FACTORY, _WORKER_REDIS
    resolved = settings if settings is not None else get_settings()
    if _WORKER_ENGINE is None or _WORKER_SESSION_FACTORY is None:
        secrets = (
            (resolved.groq_api_key.get_secret_value(),)
            if resolved.has_groq_api_key and resolved.groq_api_key is not None
            else ()
        )
        configure_logging(log_level=resolved.log_level, secrets=secrets)
        _WORKER_ENGINE = create_db_engine(
            resolved.database_url,
            pool_size=resolved.database_pool_size,
            max_overflow=resolved.database_max_overflow,
            pool_timeout=resolved.database_pool_timeout_seconds,
        )
        _WORKER_SESSION_FACTORY = create_session_factory(_WORKER_ENGINE)
    if _WORKER_REDIS is None:
        _WORKER_REDIS = create_redis_client(resolved)
    return resolved, _WORKER_SESSION_FACTORY, _WORKER_REDIS


def _reset_inherited_worker_resources() -> None:
    """Discard inherited DB pools and Redis handles cleanly after os.fork()."""
    global _WORKER_ENGINE, _WORKER_SESSION_FACTORY, _WORKER_REDIS
    if _WORKER_ENGINE is not None:
        _WORKER_ENGINE.dispose(close=False)
        _WORKER_ENGINE = None
    _WORKER_SESSION_FACTORY = None
    _WORKER_REDIS = None


def _shutdown_worker_resources() -> None:
    global _WORKER_ENGINE, _WORKER_SESSION_FACTORY, _WORKER_REDIS
    if _WORKER_REDIS is not None:
        try:
            _WORKER_REDIS.close()
        except Exception:
            logger.debug("Redis close failed on worker shutdown")
        _WORKER_REDIS = None
    if _WORKER_ENGINE is not None:
        _WORKER_ENGINE.dispose()
        _WORKER_ENGINE = None
    _WORKER_SESSION_FACTORY = None


@worker_process_init.connect
def _on_worker_process_init(**_kwargs: Any) -> None:
    """Ensure every Celery prefork child creates isolated DB and Redis pools."""
    _reset_inherited_worker_resources()
    _ensure_worker_resources()
    logger.info(
        "Celery child process initialized",
        extra={"event": "worker.process_init", "worker_id": _get_worker_id()},
    )


@worker_process_shutdown.connect
def _on_worker_process_shutdown(**_kwargs: Any) -> None:
    """Close child-process DB and Redis connections on clean worker exit."""
    logger.info(
        "Celery child process shutting down",
        extra={"event": "worker.process_shutdown", "worker_id": _get_worker_id()},
    )
    _shutdown_worker_resources()


@worker_ready.connect
def _on_worker_ready(**_kwargs: Any) -> None:
    resolved = get_settings()
    worker_id = _get_worker_id()
    ephemeral_redis = create_redis_client(resolved)
    try:
        record_worker_heartbeat(
            ephemeral_redis,
            worker_id=worker_id,
            ttl_seconds=resolved.worker_heartbeat_ttl_seconds,
            queue_name=resolved.evaluation_queue_name,
            concurrency=resolved.celery_worker_concurrency,
        )
    finally:
        try:
            ephemeral_redis.close()
        except Exception:
            logger.debug("Failed to close ephemeral ready heartbeat client")
    logger.info(
        "Celery worker ready",
        extra={
            "event": "worker.ready",
            "worker_id": worker_id,
            "queue": resolved.evaluation_queue_name,
            "concurrency": resolved.celery_worker_concurrency,
        },
    )


@worker_shutdown.connect
def _on_worker_shutdown(**_kwargs: Any) -> None:
    logger.info(
        "Celery worker shutting down cleanly",
        extra={"event": "worker.shutdown", "worker_id": _get_worker_id()},
    )
    _shutdown_worker_resources()


@celery_app.task(name="voxguard.evaluate_call_job", ignore_result=True)
def evaluate_call_job(job_id: str, correlation_id: str | None = None) -> dict[str, Any]:
    """Execute a queued/dispatched EvaluationJob safely using a fresh DB session."""
    token = set_correlation_id(correlation_id) if correlation_id else None
    resolved, session_factory, redis_client = _ensure_worker_resources()
    worker_id = _get_worker_id()
    record_worker_heartbeat(
        redis_client,
        worker_id=worker_id,
        ttl_seconds=resolved.worker_heartbeat_ttl_seconds,
        queue_name=resolved.evaluation_queue_name,
        concurrency=resolved.celery_worker_concurrency,
    )

    session = session_factory()
    try:
        api_key = (
            resolved.groq_api_key.get_secret_value()
            if resolved.has_groq_api_key and resolved.groq_api_key is not None
            else None
        )
        llm_provider = GroqLLMJudgeProvider(
            api_key=api_key,
            model=resolved.groq_llm_model,
            timeout_seconds=resolved.llm_evaluation_timeout_seconds,
            max_retries=resolved.llm_evaluation_max_retries,
            temperature=resolved.llm_evaluation_temperature,
            max_tokens=resolved.llm_evaluation_max_tokens,
            max_transcript_chars=resolved.llm_evaluation_max_transcript_chars,
        )
        eval_service = EvaluationService(
            call_repository=CallRepository(session),
            policy_repository=PolicyRepository(session),
            evaluation_repository=EvaluationRepository(session),
            llm_provider=llm_provider,
            prompt_version=resolved.llm_prompt_version,
            max_sync_semantic_failures=100,
        )
        worker_service = EvaluationJobWorkerService(
            job_repository=EvaluationJobRepository(session),
            evaluation_service=eval_service,
            retry_base_seconds=resolved.evaluation_job_retry_base_seconds,
        )
        outcome = worker_service.execute_job(
            UUID(job_id),
            worker_id=worker_id,
            lease_seconds=resolved.evaluation_job_stale_running_seconds,
        )
        return {
            "job_id": job_id,
            "outcome": outcome.outcome,
            "evaluation_id": str(outcome.evaluation_id) if outcome.evaluation_id else None,
        }
    finally:
        session.close()
        if token is not None:
            reset_correlation_id(token)


@celery_app.task(name="voxguard.dispatch_outbox_and_recover", ignore_result=True)
def dispatch_outbox_and_recover() -> dict[str, int]:
    """Recover expired crashed leases and publish pending outbox events cleanly."""
    resolved, session_factory, _redis = _ensure_worker_resources()
    session = session_factory()
    try:
        publisher = CeleryJobPublisher(celery_app, queue_name=resolved.evaluation_queue_name)
        dispatcher = OutboxDispatcherService(
            job_repository=EvaluationJobRepository(session),
            publisher=publisher,
            retry_base_seconds=resolved.evaluation_job_retry_base_seconds,
            max_outbox_attempts=resolved.outbox_max_attempts,
        )
        return dispatcher.recover_and_dispatch(limit=resolved.outbox_batch_size)
    finally:
        session.close()


@celery_app.task(name="voxguard.worker_heartbeat", ignore_result=True)
def publish_heartbeat_task() -> bool:
    """Refresh Redis heartbeat key for worker observability."""
    resolved, _sf, redis_client = _ensure_worker_resources()
    return record_worker_heartbeat(
        redis_client,
        worker_id=_get_worker_id(),
        ttl_seconds=resolved.worker_heartbeat_ttl_seconds,
        queue_name=resolved.evaluation_queue_name,
        concurrency=resolved.celery_worker_concurrency,
    )
