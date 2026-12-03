"""Tests for Phase 6 dashboard aggregation APIs, filtering, data minimization, and auth."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from voxguard.api.auth import (
    DASHBOARD_CSRF_COOKIE,
    DASHBOARD_SESSION_COOKIE,
    clear_in_memory_auth_state,
    create_session_token,
)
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
        self.kv: dict[str, str] = {}
        self.counters: dict[str, int] = {}

    def ping(self) -> bool:
        return self.healthy

    def scan_iter(self, match: str = "*", count: int = 100):
        del match, count
        return iter(self.workers.keys())

    def get(self, key: str) -> str | None:
        return self.workers.get(key) if key in self.workers else self.kv.get(key)

    def ttl(self, key: str) -> int:
        return 60 if key in self.kv else -2

    def incr(self, key: str) -> int:
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def expire(self, key: str, seconds: int) -> bool:
        del key, seconds
        return True

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        del ex
        self.kv[key] = value
        return True

    def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self.kv:
                del self.kv[key]
                removed += 1
            if key in self.counters:
                del self.counters[key]
        return removed

    def exists(self, key: str) -> int:
        return 1 if key in self.kv else 0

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
    stub_redis = _StubRedis()
    secured_app = create_app(settings=secured_settings, engine=db_engine)
    secured_app.state.redis_client = stub_redis
    secured_app.dependency_overrides[get_redis_client] = lambda: stub_redis

    with TestClient(secured_app) as c:
        try:
            clear_in_memory_auth_state()
            # Public health/session endpoints remain reachable while logged out
            assert c.get("/health/live").status_code == 200
            assert c.get("/health/ready").status_code == 200
            sess0 = c.get("/api/v1/dashboard/auth/session")
            assert sess0.status_code == 200
            assert sess0.json()["auth_required"] is True
            assert sess0.json()["authenticated"] is False

            # Consistent protection across ALL operational & sensitive read/write routes
            sample_uuid = "00000000-0000-4000-8000-000000000001"
            for route in (
                "/api/v1/dashboard/overview",
                "/api/v1/dashboard/evaluation-jobs",
                f"/api/v1/dashboard/evaluation-jobs/{sample_uuid}",
                "/api/v1/dashboard/violations",
                "/api/v1/ops/status",
                "/api/v1/calls",
                f"/api/v1/calls/{sample_uuid}",
                f"/api/v1/calls/{sample_uuid}/turns",
                f"/api/v1/calls/{sample_uuid}/violations",
                f"/api/v1/calls/{sample_uuid}/evaluations",
                f"/api/v1/violations/{sample_uuid}",
                f"/api/v1/evaluation-jobs/{sample_uuid}",
                f"/api/v1/calls/{sample_uuid}/evaluation-jobs",
                f"/api/v1/audit-jobs/{sample_uuid}",
                "/api/v1/policies",
                f"/api/v1/policies/{sample_uuid}",
            ):
                assert c.get(route).status_code == 401, f"Expected 401 on GET {route}"

            assert c.post(f"/api/v1/evaluation-jobs/{sample_uuid}/retry").status_code == 401
            assert c.post("/api/v1/calls", json={}).status_code == 401
            assert c.post(f"/api/v1/calls/{sample_uuid}/evaluate").status_code == 401
            assert c.post(f"/api/v1/calls/{sample_uuid}/evaluation-jobs").status_code == 401

            # Wrong password rejected without leaking secret
            bad_login = c.post(
                "/api/v1/dashboard/auth/login",
                json={"username": "sec-operator", "password": "wrong"},
            )
            assert bad_login.status_code == 401
            assert operator_pass not in bad_login.text
            assert hmac_key not in bad_login.text

            # Valid login issues HttpOnly Strict session cookie + CSRF cookie
            ok_login = c.post(
                "/api/v1/dashboard/auth/login",
                json={"username": "sec-operator", "password": operator_pass},
            )
            assert ok_login.status_code == 200
            assert ok_login.json()["authenticated"] is True
            assert operator_pass not in ok_login.text
            assert hmac_key not in ok_login.text
            set_cookie_raw = ", ".join(ok_login.headers.get_list("set-cookie")).lower()
            assert "httponly" in set_cookie_raw
            assert "samesite=strict" in set_cookie_raw
            captured_session_cookie = ok_login.cookies.get(DASHBOARD_SESSION_COOKIE)
            captured_csrf_cookie = ok_login.cookies.get(DASHBOARD_CSRF_COOKIE)
            assert captured_session_cookie
            assert captured_csrf_cookie

            # Authenticated access succeeds; invalid retry returns 404 (not 401)
            assert c.get("/api/v1/dashboard/overview").status_code == 200
            assert c.get("/api/v1/calls").status_code == 200
            assert c.get("/api/v1/policies").status_code == 200
            assert c.post(f"/api/v1/evaluation-jobs/{sample_uuid}/retry").status_code == 404

            # CSRF & Origin checks reject cross-origin / missing token requests on retry
            assert (
                c.post(
                    f"/api/v1/evaluation-jobs/{sample_uuid}/retry",
                    headers={"Origin": "https://evil.example"},
                ).status_code
                == 403
            )
            assert (
                c.post(
                    f"/api/v1/evaluation-jobs/{sample_uuid}/retry",
                    headers={"Origin": "null"},
                ).status_code
                == 403
            )
            assert (
                c.post(
                    f"/api/v1/evaluation-jobs/{sample_uuid}/retry",
                    headers={"Referer": "https://evil.example/form"},
                ).status_code
                == 403
            )
            assert (
                c.post(
                    f"/api/v1/evaluation-jobs/{sample_uuid}/retry",
                    headers={"Sec-Fetch-Site": "cross-site"},
                ).status_code
                == 403
            )
            assert (
                c.post(
                    f"/api/v1/evaluation-jobs/{sample_uuid}/retry",
                    headers={"Origin": "http://localhost:5173"},
                ).status_code
                == 403
            )
            assert (
                c.post(
                    f"/api/v1/evaluation-jobs/{sample_uuid}/retry",
                    headers={
                        "Origin": "http://localhost:5173",
                        "X-CSRF-Token": captured_csrf_cookie,
                    },
                ).status_code
                == 404
            )

            # CORS restricts unknown origins while permitting configured origin
            allowed = c.get("/health", headers={"Origin": "http://localhost:5173"})
            assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"
            blocked = c.get("/health", headers={"Origin": "https://evil.example"})
            assert "access-control-allow-origin" not in blocked.headers

            # Logout revokes session server-side so replaying captured cookie fails with 401
            c.post("/api/v1/dashboard/auth/logout")
            assert c.get("/api/v1/dashboard/overview").status_code == 401
            assert (
                c.get(
                    "/api/v1/dashboard/overview",
                    headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={captured_session_cookie}"},
                ).status_code
                == 401
            )
        finally:
            clear_in_memory_auth_state()


def test_login_lockout_cookie_tampering_expiry_rotation_and_secure_flag(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify login rate limiting/recovery, tampered/expired cookies, rotation, and Secure flag."""
    operator_pass = "".join(["StrongAuth", "Secret_9021!"])
    old_signing = "".join(["old-session-signing-", "secret-for-rotation-32bytes"])
    new_signing = "".join(["new-session-signing-", "secret-after-rotation-32bytes"])

    settings = Settings(
        _env_file=None,
        app_env="test",
        debug=False,
        dashboard_auth_required=True,
        dashboard_admin_username="lock-op",
        dashboard_admin_password=operator_pass,  # type: ignore[arg-type]
        dashboard_session_secret=new_signing,  # type: ignore[arg-type]
        dashboard_session_previous_secrets=old_signing,  # type: ignore[arg-type]
        dashboard_cookie_secure=True,
        dashboard_login_max_attempts=3,
        dashboard_login_window_seconds=60,
        dashboard_login_lockout_seconds=60,
        cors_allowed_origins=["https://ops.voxguard.example"],
    )
    old_settings = Settings(
        _env_file=None,
        app_env="test",
        debug=False,
        dashboard_auth_required=True,
        dashboard_admin_username="lock-op",
        dashboard_admin_password=operator_pass,  # type: ignore[arg-type]
        dashboard_session_secret=old_signing,  # type: ignore[arg-type]
    )
    stub_redis = _StubRedis()
    app = create_app(settings=settings, engine=db_engine)
    app.state.redis_client = stub_redis
    app.dependency_overrides[get_redis_client] = lambda: stub_redis

    try:
        clear_in_memory_auth_state()
        with TestClient(app) as c:
            # Tampered & invalid cookies rejected
            assert (
                c.get(
                    "/api/v1/dashboard/overview",
                    headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}=not-a-valid-token"},
                ).status_code
                == 401
            )
            valid_new = create_session_token(username="lock-op", settings=settings)
            payload_part, sig_part = valid_new.split(".", 1)
            tampered_sig = ("0" if sig_part[0] != "0" else "1") + sig_part[1:]
            assert (
                c.get(
                    "/api/v1/dashboard/overview",
                    headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={payload_part}.{tampered_sig}"},
                ).status_code
                == 401
            )

            # Secret rotation verifies token signed with previous secret
            rotated_old_token = create_session_token(username="lock-op", settings=old_settings)
            assert (
                c.get(
                    "/api/v1/dashboard/overview",
                    headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={rotated_old_token}"},
                ).status_code
                == 200
            )

            # Expired cookie rejected
            now_epoch = 1_800_000_000.0
            monkeypatch.setattr("voxguard.api.auth.time.time", lambda: now_epoch)
            short_lived = create_session_token(username="lock-op", settings=settings)
            monkeypatch.setattr(
                "voxguard.api.auth.time.time",
                lambda: now_epoch + settings.dashboard_session_ttl_seconds + 10,
            )
            assert (
                c.get(
                    "/api/v1/dashboard/overview",
                    headers={"Cookie": f"{DASHBOARD_SESSION_COOKIE}={short_lived}"},
                ).status_code
                == 401
            )

            # Login brute-force lockout -> 429 even for correct password -> recovery after TTL
            t = 1_800_010_000.0
            monkeypatch.setattr("voxguard.api.auth.time.time", lambda: t)
            for _ in range(3):
                r = c.post(
                    "/api/v1/dashboard/auth/login",
                    json={"username": "lock-op", "password": "wrong-password"},
                )
                assert r.status_code == 401

            locked_resp = c.post(
                "/api/v1/dashboard/auth/login",
                json={"username": "lock-op", "password": operator_pass},
            )
            assert locked_resp.status_code == 429
            assert int(locked_resp.headers["retry-after"]) >= 1

            # Clear Redis stub lockout (simulates TTL expiration) & advance wall clock past lockout
            stub_redis.kv.clear()
            stub_redis.counters.clear()
            monkeypatch.setattr("voxguard.api.auth.time.time", lambda: t + 65.0)
            recovered = c.post(
                "/api/v1/dashboard/auth/login",
                json={"username": "lock-op", "password": operator_pass},
            )
            assert recovered.status_code == 200
            set_cookie_raw = ", ".join(recovered.headers.get_list("set-cookie")).lower()
            assert "secure" in set_cookie_raw
    finally:
        clear_in_memory_auth_state()
