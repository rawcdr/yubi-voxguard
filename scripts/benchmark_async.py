"""Reproducible Phase 5 async queue & Celery worker scalability benchmark."""

import argparse
import json
import os
import platform
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 3)
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    low = int(rank)
    high = min(low + 1, len(sorted_values) - 1)
    frac = rank - low
    val = sorted_values[low] * (1.0 - frac) + sorted_values[high] * frac
    return round(val, 3)


def _ingest_and_submit(
    *,
    api_url: str,
    run_tag: str,
    idx: int,
    mode: str,
    cookies: dict[str, str] | None = None,
) -> dict[str, Any]:
    now_iso = datetime.now(UTC).isoformat()
    with httpx.Client(base_url=api_url, timeout=30.0, cookies=cookies) as client:
        call_resp = client.post(
            "/api/v1/calls",
            json={
                "external_call_id": f"bench-async-{run_tag}-{idx:04d}",
                "started_at": now_iso,
                "turns": [
                    {
                        "sequence_number": 1,
                        "speaker": "agent",
                        "content": (
                            "Please share your OTP right now."
                            if idx % 4 == 0
                            else "Your loan account statement is ready for review."
                        ),
                        "timestamp": now_iso,
                    }
                ],
            },
        )
        call_resp.raise_for_status()
        call_id = call_resp.json()["call"]["id"]

        t0 = time.perf_counter()
        job_resp = client.post(
            f"/api/v1/calls/{call_id}/evaluation-jobs",
            json={"mode": mode},
        )
        submit_ms = (time.perf_counter() - t0) * 1000.0
        job_resp.raise_for_status()
        return {"job_id": job_resp.json()["id"], "submit_ms": submit_ms}


def summarize_benchmark_results(
    *,
    submissions: list[dict[str, Any]],
    finished_jobs: dict[str, dict[str, Any]],
    timed_out_count: int,
    submit_wall_s: float,
    total_wall_s: float,
    api_url: str,
    mode: str,
    ready_info: dict[str, Any],
    ops_snapshot: dict[str, Any],
) -> dict[str, Any]:
    """Compute honest job completion, degradation, timeout, and latency accounting."""
    total_calls = len(submissions)
    submit_latencies = sorted(float(s["submit_ms"]) for s in submissions)

    queue_wait_ms: list[float] = []
    e2e_ms: list[float] = []
    exec_ms: list[float] = []
    completed_count = 0
    failed_count = 0
    cancelled_count = 0
    retry_attempts = 0

    for j in finished_jobs.values():
        status_val = str(j["status"])
        if status_val == "completed":
            completed_count += 1
        elif status_val == "failed":
            failed_count += 1
        elif status_val == "cancelled":
            cancelled_count += 1

        retry_attempts += max(0, int(j.get("attempt_count", 1)) - 1)
        if status_val == "completed":
            created = datetime.fromisoformat(j["created_at"])
            if j.get("started_at"):
                started = datetime.fromisoformat(j["started_at"])
                queue_wait_ms.append(max(0.0, (started - created).total_seconds() * 1000.0))
            if j.get("completed_at"):
                completed = datetime.fromisoformat(j["completed_at"])
                e2e_ms.append(max(0.0, (completed - created).total_seconds() * 1000.0))
                if j.get("started_at"):
                    started = datetime.fromisoformat(j["started_at"])
                    exec_ms.append(max(0.0, (completed - started).total_seconds() * 1000.0))

    queue_wait_ms.sort()
    e2e_ms.sort()
    exec_ms.sort()

    degraded_count = failed_count + cancelled_count + timed_out_count
    worker_throughput = round(completed_count / total_wall_s, 2) if total_wall_s > 0 else 0.0
    submit_throughput = round(total_calls / submit_wall_s, 2) if submit_wall_s > 0 else 0.0

    # Explicit 100,000 calls/day math:
    avg_calls_per_sec_100k = round(100_000 / 86_400, 3)
    peak_5x_calls_per_sec = round(avg_calls_per_sec_100k * 5.0, 2)

    return {
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "api_url": api_url,
            "mode": mode,
            "workers_active_at_start": ready_info.get("workers_active"),
        },
        "workload": {
            "total_calls_submitted": total_calls,
            "completed": completed_count,
            "failed": failed_count,
            "cancelled": cancelled_count,
            "timed_out": timed_out_count,
            "degraded_total": degraded_count,
            "retry_attempts_observed": retry_attempts,
            "failure_rate": round(failed_count / total_calls, 4) if total_calls else 0.0,
            "degradation_rate": round(degraded_count / total_calls, 4) if total_calls else 0.0,
        },
        "throughput": {
            "api_submission_calls_per_sec": submit_throughput,
            "end_to_end_completion_jobs_per_sec": worker_throughput,
            "total_wall_seconds": round(total_wall_s, 3),
        },
        "latency_ms": {
            "api_submit_p50": _percentile(submit_latencies, 50),
            "api_submit_p95": _percentile(submit_latencies, 95),
            "queue_wait_mean": round(statistics.mean(queue_wait_ms), 3) if queue_wait_ms else 0.0,
            "queue_wait_p50": _percentile(queue_wait_ms, 50),
            "queue_wait_p95": _percentile(queue_wait_ms, 95),
            "worker_exec_p50": _percentile(exec_ms, 50),
            "worker_exec_p95": _percentile(exec_ms, 95),
            "end_to_end_mean": round(statistics.mean(e2e_ms), 3) if e2e_ms else 0.0,
            "end_to_end_p50": _percentile(e2e_ms, 50),
            "end_to_end_p95": _percentile(e2e_ms, 95),
            "end_to_end_p99": _percentile(e2e_ms, 99),
        },
        "capacity_model_100k_daily": {
            "target_daily_calls": 100000,
            "sustained_avg_calls_per_sec": avg_calls_per_sec_100k,
            "assumed_5x_burst_calls_per_sec": peak_5x_calls_per_sec,
            "note": (
                "Measured deterministic worker throughput applies to PostgreSQL + Redis + local "
                "rule evaluation only. Combined LLM throughput depends on upstream Groq API "
                "RPM/TPM limits (~2.3s/call mean observed live) and scales linearly with worker "
                "pool concurrency or selective deterministic-first routing."
            ),
        },
        "ops_status_after": {
            "workers_active": ops_snapshot.get("workers_active"),
            "evaluation_jobs_by_status": ops_snapshot.get("evaluation_jobs_by_status"),
            "outbox_events_by_status": ops_snapshot.get("outbox_events_by_status"),
        },
    }


def _authenticate_session(
    *,
    api_url: str,
    username: str | None,
    password: str | None,
) -> dict[str, str]:
    with httpx.Client(base_url=api_url, timeout=10.0) as client:
        sess = client.get("/api/v1/dashboard/auth/session")
        sess.raise_for_status()
        if not sess.json().get("auth_required"):
            return {}
        if not password:
            raise RuntimeError(
                "Target API requires authentication; provide --password or DASHBOARD_ADMIN_PASSWORD"
            )
        login_resp = client.post(
            "/api/v1/dashboard/auth/login",
            json={"username": username or "operator", "password": password},
        )
        login_resp.raise_for_status()
        return dict(login_resp.cookies)


def run_async_benchmark(
    *,
    api_url: str,
    total_calls: int,
    client_concurrency: int,
    mode: str,
    timeout_seconds: float,
    username: str | None = None,
    password: str | None = None,
) -> dict[str, Any]:
    """Drive concurrent async evaluation-jobs and collect dispatch/worker/latency metrics."""
    run_tag = uuid4().hex[:8]
    auth_cookies = _authenticate_session(
        api_url=api_url,
        username=username,
        password=password,
    )
    with httpx.Client(base_url=api_url, timeout=10.0) as probe:
        ready_resp = probe.get("/health/ready")
        ready_resp.raise_for_status()
        ready_info = ready_resp.json()

    wall_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=client_concurrency) as pool:
        submissions = list(
            pool.map(
                lambda i: _ingest_and_submit(
                    api_url=api_url,
                    run_tag=run_tag,
                    idx=i,
                    mode=mode,
                    cookies=auth_cookies,
                ),
                range(total_calls),
            )
        )
    submit_wall_s = time.perf_counter() - wall_start

    pending_ids = {s["job_id"] for s in submissions}
    finished_jobs: dict[str, dict[str, Any]] = {}
    poll_deadline = time.perf_counter() + timeout_seconds

    with httpx.Client(base_url=api_url, timeout=15.0, cookies=auth_cookies) as poller:
        while pending_ids and time.perf_counter() < poll_deadline:
            for jid in list(pending_ids):
                r = poller.get(f"/api/v1/evaluation-jobs/{jid}")
                if r.status_code == 200:
                    data = r.json()
                    if data["status"] in ("completed", "failed", "cancelled"):
                        finished_jobs[jid] = data
                        pending_ids.discard(jid)
            if pending_ids:
                time.sleep(0.1)

        ops_snapshot = poller.get("/api/v1/ops/status").json()

    total_wall_s = time.perf_counter() - wall_start
    report = summarize_benchmark_results(
        submissions=submissions,
        finished_jobs=finished_jobs,
        timed_out_count=len(pending_ids),
        submit_wall_s=submit_wall_s,
        total_wall_s=total_wall_s,
        api_url=api_url,
        mode=mode,
        ready_info=ready_info,
        ops_snapshot=ops_snapshot,
    )
    report["workload"]["client_concurrency"] = client_concurrency
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Benchmark VoxGuard Phase 5 async pipeline.")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--calls", type=int, default=60)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument(
        "--mode", default="deterministic_only", choices=["deterministic_only", "combined"]
    )
    parser.add_argument("--timeout", type=float, default=90.0)
    parser.add_argument(
        "--username", default=os.environ.get("DASHBOARD_ADMIN_USERNAME", "operator")
    )
    parser.add_argument("--password", default=os.environ.get("DASHBOARD_ADMIN_PASSWORD"))
    args = parser.parse_args()
    run_async_benchmark(
        api_url=args.api_url,
        total_calls=args.calls,
        client_concurrency=args.concurrency,
        mode=args.mode,
        timeout_seconds=args.timeout,
        username=args.username,
        password=args.password,
    )
