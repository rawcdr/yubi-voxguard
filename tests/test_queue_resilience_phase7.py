"""Phase 7 queue and infrastructure failure simulation tests (DB drops, retries, recovery)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update

from voxguard.api.dependencies import get_job_publisher, get_llm_judge_provider, get_redis_client
from voxguard.core.exceptions import DatabaseOperationError, SemanticEvaluationError
from voxguard.db import EvaluationResultORM, OutboxEventORM, create_session_factory
from voxguard.domain.enums import EvaluationJobStatus, EvaluationMode, FindingSource
from voxguard.repositories import (
    CallRepository,
    EvaluationJobRepository,
    EvaluationRepository,
    PolicyRepository,
)
from voxguard.services import EvaluationJobWorkerService, EvaluationService
from voxguard.workers.dispatcher import OutboxDispatcherService


class _ToggleBroker:
    def __init__(self, *, healthy: bool = True) -> None:
        self.healthy = healthy
        self.published: list[str] = []

    def publish_evaluation_job(self, *, job_id: UUID, correlation_id=None, eta=None) -> None:
        del correlation_id, eta
        if not self.healthy:
            raise ConnectionError("Redis unavailable")
        self.published.append(str(job_id))


class _HealthStubRedis:
    def __init__(self, *, healthy: bool = True) -> None:
        self.healthy = healthy

    def ping(self) -> bool:
        return self.healthy

    def scan_iter(self, match: str = "*", count: int = 100):
        del match, count
        return iter([])

    def get(self, key: str):
        del key
        return None


class _TransientThenPassJudge:
    provider_name = "groq"
    model_name = "openai/gpt-oss-120b"

    def __init__(self, fail_times: int) -> None:
        self.fail_times = fail_times
        self.calls = 0

    def evaluate(self, *, call_id, turns, policies, prompt_version):
        del call_id, turns, policies
        self.calls += 1
        if self.calls <= self.fail_times:
            raise SemanticEvaluationError("Temporary upstream timeout", error_category="timeout")
        from voxguard.llm.schemas import LLMJudgeRawResult, LLMJudgeResponseRaw

        return LLMJudgeRawResult(
            provider_name=self.provider_name,
            model_name=self.model_name,
            prompt_version=prompt_version,
            parsed=LLMJudgeResponseRaw(findings=[]),
        )


def test_db_interruption_rolls_back_cleanly_and_worker_recovers_after_restore(
    client: TestClient,
    test_app: FastAPI,
    db_engine: Engine,
) -> None:
    """Simulated DB OperationalError rolls back cleanly; job recovers when DB restores."""
    call_resp = client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "queue-db-interruption-001",
            "started_at": "2026-12-03T15:00:00Z",
            "turns": [
                {
                    "sequence_number": 1,
                    "speaker": "agent",
                    "content": "Please share your OTP immediately.",
                    "timestamp": "2026-12-03T15:00:01Z",
                }
            ],
        },
    )
    assert call_resp.status_code == 201
    call_id = UUID(call_resp.json()["call"]["id"])

    # Simulate Redis down on creation -> queued + pending outbox
    broker = _ToggleBroker(healthy=False)
    redis_stub = _HealthStubRedis(healthy=True)
    test_app.dependency_overrides[get_job_publisher] = lambda: broker
    test_app.dependency_overrides[get_redis_client] = lambda: redis_stub
    try:
        sub = client.post(
            f"/api/v1/calls/{call_id}/evaluation-jobs",
            json={"mode": "combined"},
        )
        assert sub.status_code == 202
        job_id = UUID(sub.json()["id"])
        assert sub.json()["status"] == "queued"

        sf = create_session_factory(db_engine)
        with sf() as session:
            job_repo = EvaluationJobRepository(session)
            eval_svc = EvaluationService(
                call_repository=CallRepository(session),
                policy_repository=PolicyRepository(session),
                evaluation_repository=EvaluationRepository(session),
                llm_provider=_TransientThenPassJudge(fail_times=0),
            )
            orig_eval = eval_svc.evaluate_call

            def _drop_db_once(*args, **kwargs):
                raise DatabaseOperationError("connection reset by peer")

            eval_svc.evaluate_call = _drop_db_once  # type: ignore[method-assign]
            ws = EvaluationJobWorkerService(
                job_repository=job_repo,
                evaluation_service=eval_svc,
                retry_base_seconds=0.0,
            )
            db_drop_res = ws.execute_job(job_id, worker_id="w-db-drop")
            assert db_drop_res.outcome == "retrying"
            assert db_drop_res.job is not None
            assert db_drop_res.job.error_category == "transient_db_error"
            eval_svc.evaluate_call = orig_eval  # type: ignore[method-assign]

        # After DB rollback & Redis restore, dispatcher & worker recover cleanly
        broker.healthy = True
        with sf() as session:
            job_repo2 = EvaluationJobRepository(session)
            dispatcher = OutboxDispatcherService(
                job_repository=job_repo2,
                publisher=broker,
                retry_base_seconds=0.0,
            )
            session.execute(
                update(OutboxEventORM).values(available_at=datetime(2020, 1, 1, tzinfo=UTC))
            )
            session.commit()
            pub, deferred = dispatcher.dispatch_pending_batch(limit=10)
            assert pub >= 1 and deferred == 0

            # Worker encounters 1 transient LLM failure -> retries -> succeeds on attempt 3
            judge = _TransientThenPassJudge(fail_times=1)
            ws2 = EvaluationJobWorkerService(
                job_repository=job_repo2,
                evaluation_service=EvaluationService(
                    call_repository=CallRepository(session),
                    policy_repository=PolicyRepository(session),
                    evaluation_repository=EvaluationRepository(session),
                    llm_provider=judge,
                ),
                retry_base_seconds=0.0,
            )
            res2 = ws2.execute_job(job_id, worker_id="w-recover-1")
            assert res2.outcome == "retrying"
            # Deterministic finding was ALREADY preserved during semantic retry!
            eval_rows = list(
                session.scalars(
                    select(EvaluationResultORM).where(EvaluationResultORM.call_id == call_id)
                )
            )
            assert len(eval_rows) >= 1
            assert eval_rows[0].deterministic_violation_count == 1

            # Dispatch final retry & complete cleanly
            session.execute(
                update(OutboxEventORM).values(available_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            session.commit()
            dispatcher.dispatch_pending_batch(limit=10)
            res3 = ws2.execute_job(job_id, worker_id="w-recover-2")
            assert res3.outcome == "completed"

        # Verify final job state & ops metrics accuracy
        final_job = client.get(f"/api/v1/evaluation-jobs/{job_id}").json()
        assert final_job["status"] == EvaluationJobStatus.COMPLETED.value
        assert final_job["attempt_count"] == 3
        assert final_job["evaluation_mode"] == EvaluationMode.COMBINED.value

        viols = client.get(f"/api/v1/calls/{call_id}/violations").json()["items"]
        assert len(viols) >= 1
        assert all(v["source"] == FindingSource.DETERMINISTIC.value for v in viols)
        final_eval_viols = [v for v in viols if v["evaluation_id"] == final_job["evaluation_id"]]
        assert len(final_eval_viols) == 1

        ops = client.get("/api/v1/ops/status").json()
        assert ops["evaluation_jobs_by_status"].get("completed") == 1
        assert ops["outbox_events_by_status"].get("published") == 3
    finally:
        test_app.dependency_overrides.pop(get_job_publisher, None)
        test_app.dependency_overrides.pop(get_redis_client, None)
        test_app.dependency_overrides.pop(get_llm_judge_provider, None)
