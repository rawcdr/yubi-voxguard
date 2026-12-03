"""Reproducible Phase 1 ingestion latency and throughput benchmark."""

import os
import platform
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from voxguard.core.config import Settings
from voxguard.db import Base, create_db_engine, create_session_factory
from voxguard.domain.enums import SpeakerRole
from voxguard.main import create_app
from voxguard.repositories import AuditJobRepository, CallRepository
from voxguard.schemas.call import CallIngestRequest, TurnIngestRequest
from voxguard.services import CallIngestionService


def _build_payload(index: int, turns_per_call: int) -> CallIngestRequest:
    base_time = datetime(2026, 12, 3, 9, 0, 0, tzinfo=UTC) + timedelta(seconds=index)
    turns = [
        TurnIngestRequest(
            sequence_number=turn_idx + 1,
            speaker=SpeakerRole.AGENT if turn_idx % 2 == 0 else SpeakerRole.CUSTOMER,
            content=f"Synthetic benchmark utterance #{turn_idx + 1} for call {index}.",
            timestamp=base_time + timedelta(seconds=turn_idx * 2),
        )
        for turn_idx in range(turns_per_call)
    ]
    return CallIngestRequest(
        external_call_id=f"bench-call-{index:05d}",
        started_at=base_time,
        ended_at=base_time + timedelta(seconds=turns_per_call * 2),
        metadata={"channel": "voice", "campaign": "phase1-benchmark", "batch": index // 100},
        turns=turns,
    )


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    rank = (len(sorted_values) - 1) * (pct / 100.0)
    lower = int(rank)
    upper = min(lower + 1, len(sorted_values) - 1)
    fraction = rank - lower
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * fraction


def run_benchmark(num_calls: int = 500, http_calls: int = 100, turns_per_call: int = 8) -> None:
    """Measure local SQLite ingestion latency and throughput at service and HTTP layers."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        service_db_path = Path(tmp_dir) / "bench_service.db"
        service_engine = create_db_engine(f"sqlite:///{service_db_path}")
        Base.metadata.create_all(service_engine)
        session_factory = create_session_factory(service_engine)

        service_latencies_ms: list[float] = []
        payloads = [_build_payload(i, turns_per_call) for i in range(num_calls)]

        svc_start = time.perf_counter()
        for payload in payloads:
            t0 = time.perf_counter()
            with session_factory() as session:
                svc = CallIngestionService(
                    call_repository=CallRepository(session),
                    audit_job_repository=AuditJobRepository(session),
                )
                svc.ingest_call(payload)
            service_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        svc_total_s = time.perf_counter() - svc_start
        service_engine.dispose()

        http_db_path = Path(tmp_dir) / "bench_http.db"
        http_engine = create_db_engine(f"sqlite:///{http_db_path}")
        Base.metadata.create_all(http_engine)
        app = create_app(
            settings=Settings(app_env="test", log_level="WARNING"),
            engine=http_engine,
        )
        http_latencies_ms: list[float] = []
        http_payloads = [
            _build_payload(num_calls + i, turns_per_call).model_dump(mode="json")
            for i in range(http_calls)
        ]

        with TestClient(app) as client:
            http_start = time.perf_counter()
            for raw_payload in http_payloads:
                t0 = time.perf_counter()
                resp = client.post("/api/v1/calls", json=raw_payload)
                if resp.status_code != 201:
                    raise RuntimeError(f"Unexpected HTTP status: {resp.status_code}")
                http_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            http_total_s = time.perf_counter() - http_start
        http_engine.dispose()

    svc_sorted = sorted(service_latencies_ms)
    http_sorted = sorted(http_latencies_ms)

    print("=== VoxGuard Phase 1 Ingestion Benchmark ===")
    print(
        f"Environment: {platform.platform()} | "
        f"Python {sys.version.split()[0]} | CPUs={os.cpu_count()}"
    )
    print("Database: SQLite (WAL mode, synchronous=FULL default, single-process)")
    print(
        f"Dataset: {num_calls} service calls & {http_calls} HTTP calls, {turns_per_call} turns/call"
    )
    print("")
    print("[Service Layer: CallIngestionService.ingest_call]")
    print(f"  Total time:  {svc_total_s:.3f} s ({num_calls * turns_per_call} turns)")
    svc_cps = num_calls / svc_total_s
    svc_tps = (num_calls * turns_per_call) / svc_total_s
    print(f"  Throughput:  {svc_cps:.1f} calls/sec | {svc_tps:.1f} turns/sec")
    print(
        f"  Latency ms:  mean={statistics.mean(svc_sorted):.2f} "
        f"p50={_percentile(svc_sorted, 50):.2f} "
        f"p95={_percentile(svc_sorted, 95):.2f} "
        f"p99={_percentile(svc_sorted, 99):.2f}"
    )
    print("")
    print("[HTTP Layer: POST /api/v1/calls via ASGI TestClient]")
    print(f"  Total time:  {http_total_s:.3f} s ({http_calls * turns_per_call} turns)")
    http_cps = http_calls / http_total_s
    http_tps = (http_calls * turns_per_call) / http_total_s
    print(f"  Throughput:  {http_cps:.1f} calls/sec | {http_tps:.1f} turns/sec")
    print(
        f"  Latency ms:  mean={statistics.mean(http_sorted):.2f} "
        f"p50={_percentile(http_sorted, 50):.2f} "
        f"p95={_percentile(http_sorted, 95):.2f} "
        f"p99={_percentile(http_sorted, 99):.2f}"
    )


if __name__ == "__main__":
    run_benchmark()
