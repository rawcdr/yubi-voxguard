"""Reproducible Phase 7 Dashboard & Ops API response latency benchmark."""

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from voxguard.api.auth import clear_in_memory_auth_state
from voxguard.api.dependencies import get_redis_client
from voxguard.core.config import Settings
from voxguard.db import Base, create_db_engine, create_session_factory
from voxguard.domain.enums import EvaluationMode, SpeakerRole
from voxguard.main import create_app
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


class _BenchRedis:
    def ping(self) -> bool:
        return True

    def scan_iter(self, match: str = "*", count: int = 100) -> Iterator[str]:
        del match, count
        return iter([])

    def get(self, key: str) -> str | None:
        del key
        return None

    def close(self) -> None:
        return None


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = rank - lo
    return round(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac, 3)


def _summarize_latencies(vals: list[float], errors: int) -> dict[str, Any]:
    s = sorted(vals)
    return {
        "samples": len(s),
        "errors": errors,
        "mean_ms": round(statistics.mean(s), 3) if s else 0.0,
        "p50_ms": _percentile(s, 50),
        "p95_ms": _percentile(s, 95),
        "p99_ms": _percentile(s, 99),
    }


def run_dashboard_benchmark(*, iterations: int = 40, seed_calls: int = 25) -> dict[str, Any]:
    """Benchmark authenticated Dashboard API routes over SQLite in-process."""
    with tempfile.TemporaryDirectory() as tmp:
        engine = create_db_engine(f"sqlite:///{Path(tmp) / 'dash_bench.db'}")
        Base.metadata.create_all(engine)
        sf = create_session_factory(engine)
        now = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)

        with sf() as session:
            ingest = CallIngestionService(
                call_repository=CallRepository(session),
                audit_job_repository=AuditJobRepository(session),
            )
            eval_svc = EvaluationService(
                call_repository=CallRepository(session),
                policy_repository=PolicyRepository(session),
                evaluation_repository=EvaluationRepository(session),
            )
            job_svc = EvaluationJobService(
                call_repository=CallRepository(session),
                policy_repository=PolicyRepository(session),
                job_repository=EvaluationJobRepository(session),
            )
            worker_svc = EvaluationJobWorkerService(
                job_repository=EvaluationJobRepository(session),
                evaluation_service=eval_svc,
            )
            for i in range(seed_calls):
                call, _, _ = ingest.ingest_call(
                    CallIngestRequest(
                        external_call_id=f"dash-bench-{i:04d}",
                        started_at=now,
                        turns=[
                            TurnIngestRequest(
                                sequence_number=1,
                                speaker=SpeakerRole.AGENT,
                                content=(
                                    "Please share your OTP immediately."
                                    if i % 3 == 0
                                    else "Your inquiry has been logged."
                                ),
                                timestamp=now,
                            )
                        ],
                    )
                )
                job, _ = job_svc.submit_job(call.id, mode=EvaluationMode.DETERMINISTIC_ONLY)
                worker_svc.execute_job(job.id, worker_id="bench-w1")

        op_pass = "".join(["DashBench", "Pass_1234!"])
        hmac_secret = "".join(["bench-dashboard-hmac-", "secret-32chars-minimum-0123"])
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            app_env="test",
            debug=False,
            dashboard_auth_required=True,
            dashboard_admin_username="bench-op",
            dashboard_admin_password=op_pass,  # type: ignore[arg-type]
            dashboard_session_secret=hmac_secret,  # type: ignore[arg-type]
        )
        app = create_app(settings=settings, engine=engine)
        stub_redis = _BenchRedis()
        app.state.redis_client = stub_redis
        app.dependency_overrides[get_redis_client] = lambda: stub_redis

        endpoints = {
            "overview": "/api/v1/dashboard/overview",
            "evaluation_jobs": "/api/v1/dashboard/evaluation-jobs?limit=20&offset=0",
            "violations": "/api/v1/dashboard/violations?limit=20&offset=0",
            "ops_status": "/api/v1/ops/status",
        }
        results: dict[str, Any] = {}
        try:
            clear_in_memory_auth_state()
            with TestClient(app) as client:
                login = client.post(
                    "/api/v1/dashboard/auth/login",
                    json={"username": "bench-op", "password": op_pass},
                )
                login.raise_for_status()
                for name, url in endpoints.items():
                    lats: list[float] = []
                    errs = 0
                    for _ in range(iterations):
                        t0 = time.perf_counter()
                        r = client.get(url)
                        lats.append((time.perf_counter() - t0) * 1000.0)
                        if r.status_code != 200:
                            errs += 1
                    results[name] = _summarize_latencies(lats, errs)
        finally:
            clear_in_memory_auth_state()
            engine.dispose()

    summary = {
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "mode": f"sqlite_in_process (seeded_calls={seed_calls}, iterations={iterations})",
        },
        "endpoints": results,
    }
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Benchmark VoxGuard Dashboard API latency.")
    parser.add_argument("--iterations", type=int, default=40)
    parser.add_argument("--seed-calls", type=int, default=25)
    args = parser.parse_args()
    run_dashboard_benchmark(iterations=args.iterations, seed_calls=args.seed_calls)
