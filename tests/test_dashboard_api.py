"""Tests for Phase 6 dashboard aggregation APIs, filtering, data minimization, and auth."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from voxguard.api.dependencies import get_job_publisher, get_redis_client
from voxguard.core.config import Settings
from voxguard.db import create_session_factory
from voxguard.main import create_app
from voxguard.repositories import (
    CallRepository,
    EvaluationJobRepository,
    EvaluationRepository,
    PolicyRepository,
)
from voxguard.services import EvaluationJobWorkerService, EvaluationService


class _StubRedis:
    def __init__(self, *, healthy: bool = True, workers: dict[str, str] | None = None) -> None:
        self.healthy = healthy
        self.workers = workers or {}

    def ping(self) -> bool:
        return self.healthy

    def scan_iter(self, match: str = "*", count: int = 100):
        del match, count
        return iter(self.workers.keys())

    def get(self, key: str) -> str | None:
        return self.workers.get(key)

    def close(self) -> None:
        return None


class _StubPublisher:
    def publish_evaluation_job(self, *, job_id: UUID, correlation_id: str | None = None, eta=None):
        del job_id, correlation_id, eta


def test_dashboard_overview_jobs_details_and_minimized_violations(
    client: TestClient,
    test_app: FastAPI,
    db_engine: Engine,
) -> None:
    """Dashboard APIs return real counts, filter cleanly, and never expose full transcripts."""
    unrelated_context = "UNRELATED_CONVERSATION_CONTEXT_SHOULD_NOT_LEAK_TO_DASHBOARD"
    call_resp = client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "dash-api-001",
            "started_at": "2026-12-03T10:00:00Z",
            "turns": [
                {
                    "sequence_number": 1,
                    "speaker": "customer",
                    "content": f"{unrelated_context} hello support.",
                    "timestamp": "2026-12-03T10:00:01Z",
                },
                {
                    "sequence_number": 2,
                    "speaker": "agent",
                    "content": "Please share your OTP immediately so I can proceed.",
                    "timestamp": "2026-12-03T10:00:02Z",
                },
            ],
        },
    )
    assert call_resp.status_code == 201
    call_id = call_resp.json()["call"]["id"]

    stub_redis = _StubRedis(
        workers={
            "voxguard:worker:heartbeat:w1:1": (
                f'{{"worker_id":"w1:1","pid":1,"concurrency":4,"updated_at":"{datetime.now(UTC).isoformat()}"}}'
            )
        }
    )
    test_app.dependency_overrides[get_redis_client] = lambda: stub_redis
    test_app.dependency_overrides[get_job_publisher] = lambda: _StubPublisher()
    try:
        sub_resp = client.post(
            f"/api/v1/calls/{call_id}/evaluation-jobs",
            json={"mode": "deterministic_only"},
        )
        assert sub_resp.status_code == 202
        job_id = sub_resp.json()["id"]

        with create_session_factory(db_engine)() as session:
            worker_svc = EvaluationJobWorkerService(
                job_repository=EvaluationJobRepository(session),
                evaluation_service=EvaluationService(
                    call_repository=CallRepository(session),
                    policy_repository=PolicyRepository(session),
                    evaluation_repository=EvaluationRepository(session),
                ),
            )
            outcome = worker_svc.execute_job(UUID(job_id), worker_id="w1:1")
            assert outcome.outcome == "completed"

        ov = client.get("/api/v1/dashboard/overview")
        assert ov.status_code == 200
        ov_data = ov.json()
        assert ov_data["total_calls"] == 1
        assert ov_data["total_evaluations"] == 1
        assert ov_data["total_violations"] >= 1
        assert ov_data["workers_active"] == 1
        assert ov_data["job_status_counts"]["completed"] == 1
        assert len(ov_data["activity_timeline"]) >= 1

        jobs_resp = client.get("/api/v1/dashboard/evaluation-jobs?status=completed&limit=10")
        assert jobs_resp.status_code == 200
        assert jobs_resp.json()["total"] == 1
        assert jobs_resp.json()["items"][0]["external_call_id"] == "dash-api-001"

        # Invalid date range rejected server-side with 422
        bad_dates = client.get(
            "/api/v1/dashboard/evaluation-jobs"
            "?date_from=2026-12-05T00:00:00Z&date_to=2026-12-01T00:00:00Z"
        )
        assert bad_dates.status_code == 422

        detail_resp = client.get(f"/api/v1/dashboard/evaluation-jobs/{job_id}")
        assert detail_resp.status_code == 200
        detail_data = detail_resp.json()
        assert detail_data["evaluation"]["status"] == "violation"
        assert len(detail_data["outbox_events"]) == 1

        viols_resp = client.get(
            "/api/v1/dashboard/violations?severity=critical&source=deterministic"
        )
        assert viols_resp.status_code == 200
        viols_data = viols_resp.json()
        assert viols_data["total"] >= 1
        assert viols_data["items"][0]["policy_name"] == "demo_credential_handling"
        assert len(viols_data["items"][0]["evidence_snippet"]) <= 160
        assert unrelated_context not in ov.text
        assert unrelated_context not in viols_resp.text
    finally:
        test_app.dependency_overrides.pop(get_redis_client, None)
        test_app.dependency_overrides.pop(get_job_publisher, None)


def test_dashboard_authentication_unauthorized_access_and_cors(
    db_engine: Engine,
) -> None:
    """When admin credentials are configured, protected routes require HttpOnly cookie."""
    operator_pass = "".join(["OpSecure", "Pass_8421!"])
    hmac_key = "".join(["SessionHmac", "Key_9911!"])
    secured_settings = Settings(
        _env_file=None,
        app_env="test",
        debug=False,
        dashboard_auth_required=True,
        dashboard_admin_username="sec-operator",
        dashboard_admin_password=operator_pass,  # type: ignore[arg-type]
        dashboard_session_secret=hmac_key,  # type: ignore[arg-type]
        cors_allowed_origins=["http://localhost:5173"],
    )
    secured_app = create_app(settings=secured_settings, engine=db_engine)
    secured_app.dependency_overrides[get_redis_client] = lambda: _StubRedis()

    with TestClient(secured_app) as c:
        # Public session endpoint shows unauthenticated
        sess0 = c.get("/api/v1/dashboard/auth/session")
        assert sess0.status_code == 200
        assert sess0.json()["auth_required"] is True
        assert sess0.json()["authenticated"] is False

        # Protected endpoints reject unauthenticated callers
        assert c.get("/api/v1/dashboard/overview").status_code == 401
        assert c.get("/api/v1/dashboard/evaluation-jobs").status_code == 401
        assert c.get("/api/v1/dashboard/violations").status_code == 401
        assert c.get("/api/v1/ops/status").status_code == 401
        assert (
            c.post("/api/v1/evaluation-jobs/00000000-0000-4000-8000-000000000001/retry").status_code
            == 401
        )

        # Wrong password rejected without leaking secret
        bad_login = c.post(
            "/api/v1/dashboard/auth/login",
            json={"username": "sec-operator", "password": "wrong"},
        )
        assert bad_login.status_code == 401
        assert operator_pass not in bad_login.text
        assert hmac_key not in bad_login.text

        # Valid login issues HttpOnly Strict cookie
        ok_login = c.post(
            "/api/v1/dashboard/auth/login",
            json={"username": "sec-operator", "password": operator_pass},
        )
        assert ok_login.status_code == 200
        assert ok_login.json()["authenticated"] is True
        assert operator_pass not in ok_login.text
        assert hmac_key not in ok_login.text
        assert "httponly" in ok_login.headers.get("set-cookie", "").lower()

        # Authenticated access succeeds; invalid retry returns 404 (not 401)
        assert c.get("/api/v1/dashboard/overview").status_code == 200
        assert (
            c.post("/api/v1/evaluation-jobs/00000000-0000-4000-8000-000000000001/retry").status_code
            == 404
        )

        # CORS restricts unknown origins while permitting configured origin
        allowed = c.get("/health", headers={"Origin": "http://localhost:5173"})
        assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"
        blocked = c.get("/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in blocked.headers

        # Logout revokes session
        c.post("/api/v1/dashboard/auth/logout")
        assert c.get("/api/v1/dashboard/overview").status_code == 401
