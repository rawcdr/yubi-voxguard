# VoxGuard Architecture (Phase 5: Async Queue, PostgreSQL & Scalability)

## 1. Phase 5 Overview

Phase 5 transitions VoxGuard's safety evaluation from synchronous request-bound execution into an asynchronous, durable distributed pipeline backed by **PostgreSQL 16** (`psycopg` v3), **Redis 7**, **Celery** (JSON-only serialization), and a **transactional outbox** pattern (`outbox_events` + `evaluation_jobs`, Alembic `0005`). Synchronous endpoints remain backward compatible.

No UI dashboard is implemented in Phase 5.

---

## 2. Transactional Outbox & Worker Pipeline Architecture

```text
POST /api/v1/calls/{call_id}/evaluation-jobs  {"mode": "combined" | "deterministic_only"}
  │
  ▼  [Single PostgreSQL Transaction — Eliminates DB/Redis Dual-Write]
  ├── Insert EvaluationJob (status="queued", attempt_count=0, max_attempts=3)
  └── Insert OutboxEvent   (status="pending", payload={"job_id": ..., "correlation_id": ...})
  │
  ▼  [Best-Effort Immediate Publish + Beat Recovery Fallback]
OutboxDispatcherService
  ├── Redis healthy -> Celery.send_task(job_id) -> Outbox "published", Job "dispatched"
  └── Redis down    -> Job remains "queued", Outbox retries w/ exponential backoff
  │
  ▼  [Celery Worker Pool — JSON-only, acks_late=True, prefetch=1]
EvaluationJobWorkerService (opens/closes fresh SQLAlchemy Session per task)
  ├── 1. Atomic fenced claim: UPDATE evaluation_jobs SET status='running', attempt_count+=1, lease_expires_at=...
  │       └─► Duplicate delivery or peer worker active -> skip cleanly (at-least-once safe)
  ├── 2. Execute EvaluationService.evaluate_call() (Deterministic ALWAYS + optional LLM Judge)
  └── 3. Outcome State Machine:
          • Success (PASSED / VIOLATION w/o semantic fail) -> COMPLETED + evaluation_id
          • Retryable semantic fail & attempts < max         -> RETRYING + delayed OutboxEvent (det kept!)
          • Permanent fail OR attempts exhausted             -> FAILED + evaluation_id (det kept!)
          • Worker crash (lease_expires_at < now)            -> Dispatcher recovers RUNNING -> RETRYING/FAILED
```

---

## 3. Reliability, Security & Operational Guarantees

1. **Delivery Semantics:** VoxGuard guarantees **at-least-once delivery with idempotent DB execution**. We intentionally avoid claiming "exactly-once" network delivery; instead, atomic conditional DB row claims + `EvaluationResult` idempotency keys eliminate duplicate evaluation outputs under redelivery or worker concurrency.
2. **Zero Sensitive Broker Payloads:** Redis/Celery payloads contain only `{job_id, correlation_id}` UUID strings. Transcripts, audio, policies, and API keys are never transmitted over Redis or logged.
3. **PostgreSQL & SQLite Parity:** PostgreSQL production deployments use `psycopg` v3 connection pooling (`pool_pre_ping`, configurable `pool_size`/`max_overflow`/`pool_timeout`) and `FOR UPDATE SKIP LOCKED` for outbox scanning, while lightweight unit tests run cleanly on SQLite.
4. **Heuristic Confidence Note:** `confidence` fields on `Violation` and `EvaluationResult` represent bounded heuristic aggregation/model scores in `[0.0, 1.0]`, not calibrated statistical probabilities.
5. **Phase 4 Audit Hardening Applied:** `_compute_policy_pack_version` hashes canonical sorted rule configurations (`RuleConfig.to_dict()`), absent-offset deterministic findings do not suppress grounded same-turn semantic spans, and synchronous repeated semantic failures enforce a configurable streak bound (`sync_semantic_failure_streak_limit`).
6. **Observability (`/health/live`, `/health/ready`, `/metrics`, `/api/v1/ops/status`):** Strict separation between fast process liveness (`/health/live`), dependency readiness verifying DB `SELECT 1` + Redis `PING` + worker heartbeats (`/health/ready`), and bounded-cardinality Prometheus metrics (`status`, `mode`, `error_category` only).

---

## 4. Scalability Benchmark Methodology & 100k Calls/Day Analysis

Measured against the live local Docker Compose stack (`postgres:16-alpine`, `redis:7-alpine`, `api`, `dispatcher`, and `2` scaled `celery` worker containers x `4` concurrency = `8` worker processes on Windows 11, 12-core host) using `scripts/benchmark_async.py`:

| Workload | Calls | Concurrency | Completed / Failed | Submit Throughput | Completion Throughput | Queue Wait (p50 / p95) | E2E Latency (p50 / p95 / p99) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Async Deterministic (Postgres+Redis+Celery) | `100` | `10` | `100 / 0` (`0%` fail) | `11.06 calls/s` | `9.83 jobs/s` | `26.9 ms / 548.4 ms` | `51.2 ms / 781.6 ms / 863.8 ms` |
| Async Combined Live Groq (`openai/gpt-oss-120b`) | `2` | `2` | `2 / 0` (`0%` fail) | `4.64 calls/s` | `1.01 jobs/s` | `9.1 ms / 9.8 ms` | `1248.9 ms / 1466.8 ms / 1486.1 ms` |

### Explicit Capacity Calculations & Remaining Bottlenecks

- **Target Volume Math:** `100,000 calls/day` equals `1.157 calls/sec` sustained average (`~5.79 calls/sec` at a `5x` peak burst).
- **Deterministic Throughput Headroom:** Measured local multi-worker completion rate (`9.83 jobs/sec`) exceeds both sustained and `5x` burst volume on a single Docker Compose host.
- **Combined LLM Bottleneck & Sizing:** Full `combined` semantic evaluation averages `~1.25s–2.32s` per Groq inference call; sustaining `5.79 calls/sec` peak burst with `~2.0s` mean LLM latency requires at least `ceil(5.79 * 2.0) = 12` concurrent async LLM worker slots **plus** sufficient upstream Groq RPM/TPM quota (~350 RPM peak burst). Applying semantic evaluation selectively (or asynchronously via worker autoscaling) remains essential for cost control at full scale.
- **Local Single-Host Limits:** Local Compose benchmarks run API, DB, Redis, and workers on shared CPU; multi-node Postgres/Redis isolation and dedicated observability scraping (Prometheus/Alertmanager) + Phase 6 dashboard remain next.
