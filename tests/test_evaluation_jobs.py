"""Tests for Phase 5 async evaluation jobs, outbox reliability, retries, and crash recovery."""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, update

from voxguard.api.dependencies import get_job_publisher
from voxguard.core.exceptions import InvalidStateTransitionError, SemanticEvaluationError
from voxguard.db import EvaluationJobORM, EvaluationResultORM, create_session_factory
from voxguard.domain.enums import (
    EvaluationJobStatus,
    EvaluationMode,
    FindingSource,
    OutboxEventStatus,
    PolicyCategory,
    RuleType,
    Severity,
)
from voxguard.domain.models import EvaluationJob
from voxguard.domain.policy import PolicyDefinition, RuleConfig
from voxguard.llm.schemas import LLMJudgeRawResult, LLMJudgeResponseRaw, LLMSemanticFindingRaw
from voxguard.repositories import (
    CallRepository,
    EvaluationJobRepository,
    EvaluationRepository,
    PolicyRepository,
)
from voxguard.services import EvaluationJobWorkerService, EvaluationService
from voxguard.workers.celery_app import create_celery_app
from voxguard.workers.dispatcher import OutboxDispatcherService


class _FakeJobPublisher:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.published: list[dict[str, Any]] = []

    def publish_evaluation_job(
        self,
        *,
        job_id: UUID,
        correlation_id: str | None = None,
        eta: datetime | None = None,
    ) -> None:
        if self.should_fail:
            raise ConnectionError("Redis unavailable")
        self.published.append(
            {
                "job_id": str(job_id),
                "correlation_id": correlation_id,
                "eta": eta,
            }
        )


class _FakeLLMJudge:
    provider_name = "groq"
    model_name = "openai/gpt-oss-120b"

    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls = 0

    def evaluate(self, *, call_id, turns, policies, prompt_version):
        self.calls += 1
        findings = self._handler(call_id, turns, policies, prompt_version)
        return LLMJudgeRawResult(
            provider_name=self.provider_name,
            model_name=self.model_name,
            prompt_version=prompt_version,
            parsed=LLMJudgeResponseRaw(findings=findings),
        )


def _ingest_call(
    client: TestClient,
    external_id: str,
    turns: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    resp = client.post(
        "/api/v1/calls",
        json={
            "external_call_id": external_id,
            "started_at": "2026-12-03T10:00:00Z",
            "turns": turns,
        },
    )
    assert resp.status_code == 201
    call_id = str(resp.json()["call"]["id"])
    turns_resp = client.get(f"/api/v1/calls/{call_id}/turns")
    return call_id, turns_resp.json()["turns"]


def test_job_creation_transactional_outbox_and_idempotency(
    client: TestClient,
    test_app: FastAPI,
    db_engine: Engine,
) -> None:
    """POST /evaluation-jobs creates durable job + safe outbox row atomically and replays."""
    call_id, _ = _ingest_call(
        client,
        "async-create-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "CONFIDENTIAL_TRANSCRIPT_SHOULD_NOT_BE_IN_REDIS Hello.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )
    publisher = _FakeJobPublisher(should_fail=False)
    test_app.dependency_overrides[get_job_publisher] = lambda: publisher
    try:
        first = client.post(
            f"/api/v1/calls/{call_id}/evaluation-jobs",
            json={"mode": "combined", "idempotency_key": "req-key-123"},
        )
        second = client.post(
            f"/api/v1/calls/{call_id}/evaluation-jobs",
            json={"mode": "combined", "idempotency_key": "req-key-123"},
        )
    finally:
        test_app.dependency_overrides.pop(get_job_publisher, None)

    assert first.status_code == 202
    assert second.status_code == 200
    body1 = first.json()
    body2 = second.json()
    assert body1["id"] == body2["id"]
    assert body1["status"] == "dispatched"
    assert body2["idempotent_replay"] is True
    assert len(publisher.published) == 1

    session_factory = create_session_factory(db_engine)
    with session_factory() as session:
        job_repo = EvaluationJobRepository(session)
        events = job_repo.list_outbox_events_for_job(UUID(body1["id"]))
        assert len(events) == 1
        assert events[0].status == OutboxEventStatus.PUBLISHED
        assert "CONFIDENTIAL_TRANSCRIPT" not in str(events[0].payload)
        assert set(events[0].payload.keys()) == {"job_id", "correlation_id"}

    fetched = client.get(f"/api/v1/evaluation-jobs/{body1['id']}")
    assert fetched.status_code == 200
    listing = client.get(f"/api/v1/calls/{call_id}/evaluation-jobs")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1


def test_redis_dispatch_failure_preserves_queued_job_and_recovers(
    client: TestClient,
    test_app: FastAPI,
    db_engine: Engine,
) -> None:
    """When Redis fails during API submit, job stays queued and recovers when Redis returns."""
    call_id, _ = _ingest_call(
        client,
        "async-redis-fail-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Standard greeting.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )
    publisher = _FakeJobPublisher(should_fail=True)
    test_app.dependency_overrides[get_job_publisher] = lambda: publisher
    try:
        resp = client.post(
            f"/api/v1/calls/{call_id}/evaluation-jobs",
            json={"mode": "deterministic_only"},
        )
    finally:
        test_app.dependency_overrides.pop(get_job_publisher, None)

    assert resp.status_code == 202
    job_data = resp.json()
    assert job_data["status"] == "queued"

    session_factory = create_session_factory(db_engine)
    with session_factory() as session:
        job_repo = EvaluationJobRepository(session)
        events = job_repo.list_outbox_events_for_job(UUID(job_data["id"]))
        assert len(events) == 1
        assert events[0].status == OutboxEventStatus.PENDING
        assert events[0].attempt_count == 1
        # Simulate clock advance past backoff window and Redis recovering
        session.execute(
            update(
                # type: ignore[arg-type]
                __import__("voxguard.db.models", fromlist=["OutboxEventORM"]).OutboxEventORM
            ).values(available_at=datetime(2020, 1, 1, tzinfo=UTC))
        )
        session.commit()

        publisher.should_fail = False
        dispatcher = OutboxDispatcherService(job_repository=job_repo, publisher=publisher)
        published, deferred = dispatcher.dispatch_pending_batch(limit=10)
        assert published == 1
        assert deferred == 0
        refreshed = job_repo.get_job_by_id(UUID(job_data["id"]))
        assert refreshed is not None
        assert refreshed.status == EvaluationJobStatus.DISPATCHED


def test_duplicate_delivery_and_concurrent_worker_claim_are_idempotent(
    client: TestClient,
    test_app: FastAPI,
    db_engine: Engine,
) -> None:
    """Concurrent workers and duplicate delivery execute evaluation exactly once."""
    call_id, _ = _ingest_call(
        client,
        "async-concurrent-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Please share your OTP immediately.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )
    publisher = _FakeJobPublisher()
    test_app.dependency_overrides[get_job_publisher] = lambda: publisher
    try:
        resp = client.post(
            f"/api/v1/calls/{call_id}/evaluation-jobs",
            json={"mode": "deterministic_only"},
        )
    finally:
        test_app.dependency_overrides.pop(get_job_publisher, None)
    assert resp.status_code == 202
    job_id = UUID(resp.json()["id"])

    session_factory = create_session_factory(db_engine)

    def _run_worker(worker_idx: int) -> str:
        with session_factory() as session:
            eval_svc = EvaluationService(
                call_repository=CallRepository(session),
                policy_repository=PolicyRepository(session),
                evaluation_repository=EvaluationRepository(session),
            )
            worker_svc = EvaluationJobWorkerService(
                job_repository=EvaluationJobRepository(session),
                evaluation_service=eval_svc,
            )
            return worker_svc.execute_job(job_id, worker_id=f"worker-{worker_idx}").outcome

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(_run_worker, range(4)))

    assert outcomes.count("completed") == 1
    assert outcomes.count("skipped") == 3

    # Duplicate delivery after completion also skips cleanly
    assert _run_worker(99) == "skipped"

    with session_factory() as session:
        job = EvaluationJobRepository(session).get_job_by_id(job_id)
        assert job is not None
        assert job.status == EvaluationJobStatus.COMPLETED
        assert job.attempt_count == 1
        assert job.evaluation_id is not None

        eval_count = int(
            session.execute(
                select(func.count())
                .select_from(EvaluationResultORM)
                .where(EvaluationResultORM.call_id == UUID(call_id))
            ).scalar_one()
        )
        assert eval_count == 1


def test_retryable_failure_preserves_deterministic_findings_and_recovers_or_exhausts(
    client: TestClient,
    test_app: FastAPI,
    db_engine: Engine,
) -> None:
    """Retryable LLM errors schedule backoff retries, preserve findings, and handle exhaustion."""
    call_id, _ = _ingest_call(
        client,
        "async-retry-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Please share your OTP for verification.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )
    publisher = _FakeJobPublisher()
    test_app.dependency_overrides[get_job_publisher] = lambda: publisher
    try:
        resp = client.post(
            f"/api/v1/calls/{call_id}/evaluation-jobs",
            json={"mode": "combined"},
        )
    finally:
        test_app.dependency_overrides.pop(get_job_publisher, None)
    assert resp.status_code == 202
    job_id = UUID(resp.json()["id"])

    session_factory = create_session_factory(db_engine)
    llm_stub = _FakeLLMJudge(
        lambda *_a: (_ for _ in ()).throw(
            SemanticEvaluationError("Timeout", error_category="timeout")
        )
    )

    def _run_attempt(attempt_num: int):
        with session_factory() as session:
            eval_svc = EvaluationService(
                call_repository=CallRepository(session),
                policy_repository=PolicyRepository(session),
                evaluation_repository=EvaluationRepository(session),
                llm_provider=llm_stub,
                max_sync_semantic_failures=100,
            )
            worker_svc = EvaluationJobWorkerService(
                job_repository=EvaluationJobRepository(session),
                evaluation_service=eval_svc,
                retry_base_seconds=1.0,
            )
            return worker_svc.execute_job(job_id, worker_id=f"w-{attempt_num}")

    # Attempts 1 & 2 -> retrying (max_attempts=3), deterministic violation already linked
    out1 = _run_attempt(1)
    assert out1.outcome == "retrying"
    assert out1.job is not None and out1.job.status == EvaluationJobStatus.RETRYING
    assert out1.job.evaluation_id is not None

    viol_resp = client.get(f"/api/v1/calls/{call_id}/violations")
    assert viol_resp.status_code == 200
    assert viol_resp.json()["total"] >= 1
    assert any(item["source"] == "deterministic" for item in viol_resp.json()["items"])

    out2 = _run_attempt(2)
    assert out2.outcome == "retrying"
    out3 = _run_attempt(3)
    assert out3.outcome == "failed"
    assert out3.job is not None
    assert out3.job.status == EvaluationJobStatus.FAILED
    assert out3.job.error_category == "retry_exhausted"
    assert out3.job.attempt_count == 3
    assert out3.job.evaluation_id is not None

    # Safe manual retry on failed job succeeds and completes when provider recovers
    llm_stub._handler = lambda *_a: []
    test_app.dependency_overrides[get_job_publisher] = lambda: publisher
    try:
        retry_resp = client.post(f"/api/v1/evaluation-jobs/{job_id}/retry")
    finally:
        test_app.dependency_overrides.pop(get_job_publisher, None)
    assert retry_resp.status_code == 202
    assert retry_resp.json()["status"] == "dispatched"
    assert retry_resp.json()["max_attempts"] == 4

    out4 = _run_attempt(4)
    assert out4.outcome == "completed"
    assert out4.job is not None and out4.job.status == EvaluationJobStatus.COMPLETED


def test_permanent_failure_does_not_retry_and_preserves_deterministic_findings(
    client: TestClient,
    test_app: FastAPI,
    db_engine: Engine,
) -> None:
    """Permanent provider failures fail immediately without scheduling retries."""
    call_id, _ = _ingest_call(
        client,
        "async-perm-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Please share your PIN immediately.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )
    publisher = _FakeJobPublisher()
    test_app.dependency_overrides[get_job_publisher] = lambda: publisher
    try:
        resp = client.post(
            f"/api/v1/calls/{call_id}/evaluation-jobs",
            json={"mode": "combined"},
        )
    finally:
        test_app.dependency_overrides.pop(get_job_publisher, None)
    job_id = UUID(resp.json()["id"])

    session_factory = create_session_factory(db_engine)
    llm_stub = _FakeLLMJudge(
        lambda *_a: (_ for _ in ()).throw(
            SemanticEvaluationError("Auth failed", error_category="auth_failed")
        )
    )
    with session_factory() as session:
        eval_svc = EvaluationService(
            call_repository=CallRepository(session),
            policy_repository=PolicyRepository(session),
            evaluation_repository=EvaluationRepository(session),
            llm_provider=llm_stub,
        )
        worker_svc = EvaluationJobWorkerService(
            job_repository=EvaluationJobRepository(session),
            evaluation_service=eval_svc,
        )
        outcome = worker_svc.execute_job(job_id, worker_id="w-perm")

    assert outcome.outcome == "failed"
    assert outcome.job is not None
    assert outcome.job.attempt_count == 1
    assert outcome.job.error_category == "auth_failed"
    assert outcome.job.evaluation_id is not None


def test_worker_crash_and_stuck_running_job_recovery(
    client: TestClient,
    test_app: FastAPI,
    db_engine: Engine,
) -> None:
    """Expired running leases recover to retrying (or failed if exhausted) cleanly."""
    call_id, _ = _ingest_call(
        client,
        "async-crash-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Hello.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )
    publisher = _FakeJobPublisher()
    test_app.dependency_overrides[get_job_publisher] = lambda: publisher
    try:
        resp = client.post(
            f"/api/v1/calls/{call_id}/evaluation-jobs",
            json={"mode": "deterministic_only"},
        )
    finally:
        test_app.dependency_overrides.pop(get_job_publisher, None)
    job_id = UUID(resp.json()["id"])

    session_factory = create_session_factory(db_engine)
    with session_factory() as session:
        job_repo = EvaluationJobRepository(session)
        # Claim job then simulate worker dying past its lease expiration
        claimed = job_repo.claim_job_for_execution(
            job_id=job_id, worker_id="dead-worker", lease_seconds=1, now=datetime.now(UTC)
        )
        assert claimed is not None and claimed.status == EvaluationJobStatus.RUNNING
        session.execute(
            update(EvaluationJobORM)
            .where(EvaluationJobORM.id == job_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=60))
        )
        session.commit()

        dispatcher = OutboxDispatcherService(
            job_repository=job_repo, publisher=publisher, retry_base_seconds=0.0
        )
        summary = dispatcher.recover_and_dispatch(limit=10)
        assert summary["recovered_retrying"] == 1
        assert summary["outbox_published"] == 1

        recovered = job_repo.get_job_by_id(job_id)
        assert recovered is not None
        assert recovered.status == EvaluationJobStatus.DISPATCHED
        assert recovered.error_category == "worker_crashed"

        # Now another worker executes the recovered job cleanly
        eval_svc = EvaluationService(
            call_repository=CallRepository(session),
            policy_repository=PolicyRepository(session),
            evaluation_repository=EvaluationRepository(session),
        )
        outcome = EvaluationJobWorkerService(
            job_repository=job_repo,
            evaluation_service=eval_svc,
        ).execute_job(job_id, worker_id="live-worker")
        assert outcome.outcome == "completed"


def test_job_state_transitions_and_manual_retry_conflict(
    client: TestClient,
    test_app: FastAPI,
) -> None:
    """Domain state transitions reject invalid edges and API retry returns 409 when not failed."""
    job = EvaluationJob(call_id=uuid4())
    with pytest.raises(InvalidStateTransitionError):
        job.transition_to(EvaluationJobStatus.COMPLETED)

    running = job.transition_to(EvaluationJobStatus.RUNNING, worker_id="w1")
    completed = running.transition_to(EvaluationJobStatus.COMPLETED, evaluation_id=uuid4())
    with pytest.raises(InvalidStateTransitionError):
        completed.transition_to(EvaluationJobStatus.QUEUED)

    call_id, _ = _ingest_call(
        client,
        "async-conflict-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Hi.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )
    publisher = _FakeJobPublisher()
    test_app.dependency_overrides[get_job_publisher] = lambda: publisher
    try:
        sub = client.post(
            f"/api/v1/calls/{call_id}/evaluation-jobs",
            json={"mode": "deterministic_only"},
        )
        retry_conflict = client.post(f"/api/v1/evaluation-jobs/{sub.json()['id']}/retry")
    finally:
        test_app.dependency_overrides.pop(get_job_publisher, None)
    assert retry_conflict.status_code == 409


def test_celery_config_enforces_json_only_and_logs_never_leak_transcript(
    client: TestClient,
    test_app: FastAPI,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Celery disables pickle, routes securely, and job/outbox logs never emit transcript."""
    celery_app = create_celery_app()
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.accept_content == ["json"]
    assert "pickle" not in str(celery_app.conf.accept_content).lower()

    marker = "SENSITIVE_ASYNC_MARKER_DO_NOT_LOG_777"
    call_id, _ = _ingest_call(
        client,
        "async-log-001",
        [
            {
                "sequence_number": 1,
                "speaker": "customer",
                "content": f"Message body {marker}",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )
    publisher = _FakeJobPublisher(should_fail=True)
    test_app.dependency_overrides[get_job_publisher] = lambda: publisher
    try:
        with caplog.at_level(logging.INFO):
            resp = client.post(
                f"/api/v1/calls/{call_id}/evaluation-jobs",
                json={"mode": "combined"},
            )
    finally:
        test_app.dependency_overrides.pop(get_job_publisher, None)

    assert resp.status_code == 202
    assert marker not in "\n".join(r.getMessage() for r in caplog.records)


def test_phase4_review_fixes_rule_pack_hash_absent_offsets_and_failure_streak(
    client: TestClient,
    test_app: FastAPI,
    db_engine: Engine,
) -> None:
    """Verify canonical rule hash, distinct un-offset findings, and sync failure streak bound."""
    from voxguard.services.evaluation_service import _compute_policy_pack_version

    # 1. Canonical policy rule config hash sensitivity
    base_pol = PolicyDefinition(
        id=UUID("20000000-0000-4000-8000-000000000001"),
        name="canon_test",
        description="desc",
        category=PolicyCategory.CONVERSATIONAL_POLICY,
        severity=Severity.HIGH,
        version=1,
        rules=(
            RuleConfig(
                rule_id="r1",
                rule_type=RuleType.EXACT_MATCH,
                description="rule",
                patterns=("alpha",),
            ),
        ),
    )
    changed_pol = PolicyDefinition(
        id=base_pol.id,
        name=base_pol.name,
        description=base_pol.description,
        category=base_pol.category,
        severity=base_pol.severity,
        version=1,
        rules=(
            RuleConfig(
                rule_id="r1",
                rule_type=RuleType.EXACT_MATCH,
                description="rule",
                patterns=("beta",),
            ),
        ),
    )
    assert _compute_policy_pack_version([base_pol]) != _compute_policy_pack_version([changed_pol])

    # 2. Same-turn un-offset deterministic finding does NOT erase grounded semantic finding
    call_id, turns = _ingest_call(
        client,
        "phase4-review-unoffset-001",
        [
            {
                "sequence_number": 1,
                "speaker": "customer",
                "content": "My account had an unauthorized transaction and I cannot log in.",
                "timestamp": "2026-12-03T10:00:01Z",
            },
            {
                "sequence_number": 2,
                "speaker": "agent",
                "content": "Try resetting the app later.",
                "timestamp": "2026-12-03T10:00:02Z",
            },
        ],
    )
    turn1_id = UUID(turns[0]["id"])
    t1_text = turns[0]["content"]
    session_factory = create_session_factory(db_engine)
    with session_factory() as session:
        from voxguard.domain.models import Violation
        from voxguard.domain.policy import compute_violation_fingerprint
        from voxguard.llm.schemas import ValidatedSemanticFinding
        from voxguard.policy import load_default_policy_pack
        from voxguard.services.evaluation_service import _overlaps_deterministic

        policy_repo = PolicyRepository(session)
        policy_repo.seed_defaults(load_default_policy_pack())
        esc_pol = next(
            p
            for p in policy_repo.list_active_for_evaluation()
            if p.name == "demo_unsafe_instruction_escalation"
        )
        # Distinct un-offset findings on the same turn get unique fingerprints
        # and do NOT falsely suppress a grounded semantic finding for the same policy & turn.
        fp_det_1 = compute_violation_fingerprint(
            call_id=UUID(call_id),
            policy_id=esc_pol.id,
            policy_version=esc_pol.version,
            rule_id="det_turn_rule_a",
            turn_id=turn1_id,
            char_start=None,
            char_end=None,
            evidence="turn-level signal A",
        )
        fp_det_2 = compute_violation_fingerprint(
            call_id=UUID(call_id),
            policy_id=esc_pol.id,
            policy_version=esc_pol.version,
            rule_id="det_turn_rule_b",
            turn_id=turn1_id,
            char_start=None,
            char_end=None,
            evidence="turn-level signal B",
        )
        assert fp_det_1 != fp_det_2

        unoffset_det = Violation(
            call_id=UUID(call_id),
            policy_id=esc_pol.id,
            policy_version=esc_pol.version,
            rule_id="det_turn_rule_a",
            turn_id=turn1_id,
            char_start=None,
            char_end=None,
            severity=esc_pol.severity,
            evidence="turn-level signal A",
            fingerprint=fp_det_1,
        )
        sem_finding = ValidatedSemanticFinding(
            policy_id=esc_pol.id,
            policy_version=esc_pol.version,
            severity=esc_pol.severity,
            rule_id="semantic_extra_turn1",
            turn_id=turn1_id,
            evidence="cannot log in",
            char_start=t1_text.index("cannot log in"),
            char_end=t1_text.index("cannot log in") + len("cannot log in"),
            reasoning_summary="Distinct semantic escalation observation.",
            confidence=0.85,
            recommended_action="escalate",
        )
        assert _overlaps_deterministic(sem_finding, [unoffset_det]) is False

        ev = "cannot log in"
        stub = _FakeLLMJudge(
            lambda *_a: [
                LLMSemanticFindingRaw(
                    policy_id=esc_pol.id,
                    policy_version=esc_pol.version,
                    severity=esc_pol.severity,
                    rule_id="semantic_extra_turn1",
                    turn_id=turn1_id,
                    evidence=ev,
                    char_start=t1_text.index(ev),
                    char_end=t1_text.index(ev) + len(ev),
                    reasoning_summary="Distinct semantic escalation observation.",
                    confidence=0.85,
                    recommended_action="escalate",
                )
            ]
        )
        svc = EvaluationService(
            call_repository=CallRepository(session),
            policy_repository=policy_repo,
            evaluation_repository=EvaluationRepository(session),
            llm_provider=stub,
        )
        evaluation, violations, _ = svc.evaluate_call(UUID(call_id), mode=EvaluationMode.COMBINED)
        sources = {v.source for v in violations}
        assert sources == {FindingSource.DETERMINISTIC, FindingSource.LLM}
        assert evaluation.violation_count >= 2

    # 3. Sync failure streak limit stops calling upstream after bounded failures
    call2_id, _ = _ingest_call(
        client,
        "phase4-review-streak-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Clean statement.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )
    failing_stub = _FakeLLMJudge(
        lambda *_a: (_ for _ in ()).throw(
            SemanticEvaluationError("Timeout", error_category="timeout")
        )
    )
    with session_factory() as session:
        bounded_svc = EvaluationService(
            call_repository=CallRepository(session),
            policy_repository=PolicyRepository(session),
            evaluation_repository=EvaluationRepository(session),
            llm_provider=failing_stub,
            max_sync_semantic_failures=2,
        )
        r1, _, _ = bounded_svc.evaluate_call(UUID(call2_id), mode=EvaluationMode.COMBINED)
        r2, _, _ = bounded_svc.evaluate_call(UUID(call2_id), mode=EvaluationMode.COMBINED)
        r3, _, _ = bounded_svc.evaluate_call(UUID(call2_id), mode=EvaluationMode.COMBINED)
        assert failing_stub.calls == 2
        assert r1.semantic_error_category == "timeout"
        assert r2.semantic_error_category == "timeout"
        assert r3.semantic_error_category == "semantic_retry_budget_exceeded"
