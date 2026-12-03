"""Tests for liveness, readiness (DB + Redis + worker checks), and bounded metrics."""

from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

from voxguard.api.dependencies import get_redis_client


class _FakeRedis:
    def __init__(self, *, healthy: bool = True, workers: dict[str, str] | None = None) -> None:
        self.healthy = healthy
        self.workers = workers or {}

    def ping(self) -> bool:
        if not self.healthy:
            raise RedisConnectionError("redis down")
        return True

    def scan_iter(self, match: str = "*", count: int = 100):
        del match, count
        return iter(self.workers.keys())

    def get(self, key: str) -> str | None:
        return self.workers.get(key)


def test_liveness_and_readiness_with_healthy_and_unavailable_redis_and_worker(
    client: TestClient,
    test_app: FastAPI,
) -> None:
    """Verify /health/live, /health/ready, Redis down 503, and worker heartbeat readiness."""
    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json()["status"] == "alive"

    # Redis healthy, zero workers
    fake_redis = _FakeRedis(healthy=True, workers={})
    test_app.dependency_overrides[get_redis_client] = lambda: fake_redis
    try:
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json()["database_ok"] is True
        assert ready.json()["redis_ok"] is True
        assert ready.json()["workers_available"] is False

        require_worker_resp = client.get("/health/ready?require_worker=true")
        assert require_worker_resp.status_code == 503

        # Add active worker heartbeat
        fake_redis.workers["voxguard:worker:heartbeat:host:1"] = (
            f'{{"worker_id":"host:1","pid":1,"updated_at":"{datetime.now(UTC).isoformat()}"}}'
        )
        worker_ready = client.get("/health/ready?require_worker=true")
        assert worker_ready.status_code == 200
        assert worker_ready.json()["workers_active"] == 1

        # Simulate Redis failure -> readiness returns 503
        fake_redis.healthy = False
        down_resp = client.get("/health/ready")
        assert down_resp.status_code == 503
        assert down_resp.json()["redis_ok"] is False
    finally:
        test_app.dependency_overrides.pop(get_redis_client, None)


def test_metrics_and_ops_status_expose_bounded_labels_only(
    client: TestClient,
    test_app: FastAPI,
) -> None:
    """Prometheus /metrics and /api/v1/ops/status report counts without high-cardinality IDs."""
    fake_redis = _FakeRedis(healthy=True, workers={})
    test_app.dependency_overrides[get_redis_client] = lambda: fake_redis
    try:
        call_resp = client.post(
            "/api/v1/calls",
            json={
                "external_call_id": "ops-metrics-call-001",
                "started_at": "2026-12-03T10:00:00Z",
                "turns": [
                    {
                        "sequence_number": 1,
                        "speaker": "agent",
                        "content": "Safe message.",
                        "timestamp": "2026-12-03T10:00:01Z",
                    }
                ],
            },
        )
        assert call_resp.status_code == 201
        call_id = call_resp.json()["call"]["id"]

        client.post(f"/api/v1/calls/{call_id}/evaluate")

        ops = client.get("/api/v1/ops/status")
        assert ops.status_code == 200
        ops_body = ops.json()
        assert ops_body["database_ok"] is True
        assert ops_body["redis_ok"] is True

        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        text = metrics.text
        assert "voxguard_evaluations_total" in text
        assert "voxguard_worker_heartbeats_active" in text
        assert call_id not in text
    finally:
        test_app.dependency_overrides.pop(get_redis_client, None)
