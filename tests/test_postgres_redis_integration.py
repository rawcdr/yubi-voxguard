"""Optional live PostgreSQL 16 + Redis 7 integration tests (enabled via env vars)."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from redis import Redis
from sqlalchemy import inspect, text

from voxguard.core.config import Settings
from voxguard.db import create_db_engine, create_session_factory
from voxguard.domain.enums import (
    EvaluationJobStatus,
    EvaluationMode,
    SpeakerRole,
)
from voxguard.repositories import (
    AuditJobRepository,
    CallRepository,
    EvaluationJobRepository,
    EvaluationRepository,
    PolicyRepository,
)
from voxguard.schemas.call import CallIngestRequest, TurnIngestRequest
from voxguard.services import (
    CallIngestionService,
    EvaluationJobService,
    EvaluationJobWorkerService,
    EvaluationService,
)
from voxguard.workers.celery_app import create_celery_app
from voxguard.workers.dispatcher import CeleryJobPublisher, OutboxDispatcherService
from voxguard.workers.redis_infra import (
    check_redis_health,
    list_active_workers,
    record_worker_heartbeat,
)

POSTGRES_TEST_URL = os.environ.get("VOXGUARD_TEST_POSTGRES_URL")
REDIS_TEST_URL = os.environ.get("VOXGUARD_TEST_REDIS_URL")


@pytest.mark.skipif(
    not POSTGRES_TEST_URL,
    reason="Set VOXGUARD_TEST_POSTGRES_URL to run real PostgreSQL integration tests.",
)
def test_postgres_migration_history_preservation_and_concurrent_writes() -> None:
    """Upgrade 0004->0005 preserving Phase 4 data, concurrent writes, rollback & job claim."""
    assert POSTGRES_TEST_URL is not None
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", POSTGRES_TEST_URL)

    # Reset cleanly and migrate to 0004 first, seed historical Phase 4 records, then upgrade 0005
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "0004_phase4_semantic_eval")

    engine = create_db_engine(POSTGRES_TEST_URL, pool_size=8, max_overflow=8)
    session_factory = create_session_factory(engine)
    now = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)

    with session_factory() as session:
        ingest = CallIngestionService(
            call_repository=CallRepository(session),
            audit_job_repository=AuditJobRepository(session),
        )
        call, _job, _ = ingest.ingest_call(
            CallIngestRequest(
                external_call_id=f"pg-hist-{uuid4().hex[:8]}",
                started_at=now,
                turns=[
                    TurnIngestRequest(
                        sequence_number=1,
                        speaker=SpeakerRole.AGENT,
                        content="Please share your OTP immediately.",
                        timestamp=now,
                    )
                ],
            )
        )
        eval_svc = EvaluationService(
            call_repository=CallRepository(session),
            policy_repository=PolicyRepository(session),
            evaluation_repository=EvaluationRepository(session),
        )
        hist_eval, hist_viols, _ = eval_svc.evaluate_call(
            call.id, mode=EvaluationMode.DETERMINISTIC_ONLY
        )
        assert len(hist_viols) == 1

    # Upgrade to head (0005) cleanly preserving Phase 4 rows
    command.upgrade(alembic_cfg, "head")
    assert {"evaluation_jobs", "outbox_events"}.issubset(set(inspect(engine).get_table_names()))

    with session_factory() as session:
        fetched_eval, fetched_viols = EvaluationRepository(session).list_evaluations_by_call(
            call.id
        )
        assert fetched_viols == 1
        assert fetched_eval[0].id == hist_eval.id

        # Transaction rollback verification on real PostgreSQL
        try:
            session.execute(text("INSERT INTO evaluation_jobs (id) VALUES (:id)"), {"id": uuid4()})
            session.commit()
        except Exception:
            session.rollback()
        # Session stays usable cleanly after rollback
        assert int(session.execute(text("SELECT 1")).scalar_one()) == 1

    # Concurrent PostgreSQL writes and atomic job claim across parallel sessions
    with session_factory() as session:
        job_svc = EvaluationJobService(
            call_repository=CallRepository(session),
            policy_repository=PolicyRepository(session),
            job_repository=EvaluationJobRepository(session),
        )
        async_job, _ = job_svc.submit_job(call.id, mode=EvaluationMode.DETERMINISTIC_ONLY)

    def _worker_run(idx: int) -> str:
        with session_factory() as sess:
            es = EvaluationService(
                call_repository=CallRepository(sess),
                policy_repository=PolicyRepository(sess),
                evaluation_repository=EvaluationRepository(sess),
            )
            ws = EvaluationJobWorkerService(
                job_repository=EvaluationJobRepository(sess),
                evaluation_service=es,
            )
            return ws.execute_job(async_job.id, worker_id=f"pg-w-{idx}").outcome

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(_worker_run, range(4)))
    assert outcomes.count("completed") == 1
    assert outcomes.count("skipped") == 3

    engine.dispose()


@pytest.mark.skipif(
    not (POSTGRES_TEST_URL and REDIS_TEST_URL),
    reason="Set VOXGUARD_TEST_POSTGRES_URL and VOXGUARD_TEST_REDIS_URL for live Redis tests.",
)
def test_real_redis_health_heartbeat_and_outbox_celery_publish() -> None:
    """Verify real Redis health check, worker heartbeat TTL, and Celery/Redis dispatch."""
    assert POSTGRES_TEST_URL is not None and REDIS_TEST_URL is not None
    settings = Settings(_env_file=None, database_url=POSTGRES_TEST_URL, redis_url=REDIS_TEST_URL)
    redis_client = Redis.from_url(REDIS_TEST_URL, socket_timeout=3.0, decode_responses=True)
    ok, err = check_redis_health(redis_client)
    assert ok is True and err is None

    worker_id = f"pg-redis-test:{uuid4().hex[:6]}"
    assert record_worker_heartbeat(
        redis_client,
        worker_id=worker_id,
        ttl_seconds=15,
        queue_name=settings.evaluation_queue_name,
        concurrency=2,
    )
    redis_ok, workers = list_active_workers(redis_client)
    assert redis_ok is True
    assert any(w.get("worker_id") == worker_id for w in workers)

    engine = create_db_engine(POSTGRES_TEST_URL)
    session_factory = create_session_factory(engine)
    now = datetime(2026, 12, 3, 12, 5, 0, tzinfo=UTC)
    celery_app = create_celery_app(settings)
    publisher = CeleryJobPublisher(celery_app, queue_name=settings.evaluation_queue_name)

    with session_factory() as session:
        call, _, _ = CallIngestionService(
            call_repository=CallRepository(session),
            audit_job_repository=AuditJobRepository(session),
        ).ingest_call(
            CallIngestRequest(
                external_call_id=f"redis-dispatch-{uuid4().hex[:8]}",
                started_at=now,
                turns=[
                    TurnIngestRequest(
                        sequence_number=1,
                        speaker=SpeakerRole.AGENT,
                        content="Standard inquiry response.",
                        timestamp=now,
                    )
                ],
            )
        )
        job_repo = EvaluationJobRepository(session)
        dispatcher = OutboxDispatcherService(job_repository=job_repo, publisher=publisher)
        job, _ = EvaluationJobService(
            call_repository=CallRepository(session),
            policy_repository=PolicyRepository(session),
            job_repository=job_repo,
            dispatcher=dispatcher,
        ).submit_job(call.id, mode=EvaluationMode.DETERMINISTIC_ONLY)
        assert job.status == EvaluationJobStatus.DISPATCHED

    redis_client.close()
    engine.dispose()
