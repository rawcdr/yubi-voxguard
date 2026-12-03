# VoxGuard Architecture (Phases 0–7: Production Hardening, Dashboard & Async Pipeline)

## 1. System Overview

Phase 5 transitions VoxGuard's safety evaluation from synchronous request-bound execution into an asynchronous, durable distributed pipeline backed by **PostgreSQL 16** (`psycopg` v3), **Redis 7**, **Celery** (JSON-only serialization), and a **transactional outbox** (`outbox_events` + `evaluation_jobs`, Alembic `0005`). Synchronous endpoints remain backward compatible.

Phase 6 adds an **Operations Dashboard & Monitoring UI** (`frontend/` React 19 + TypeScript + Vite 6 + Nginx `1.27-alpine` container) with data-minimized aggregations. Phase 7 hardens endpoint auth parity, server-side logout revocation, login lockout, CSRF Origin/`X-CSRF-Token` checks, secret rotation, and `APP_ENV=production` startup guards.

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

## 4. Scalability Benchmark Results & 100k Calls/Day Capacity Analysis

Measured locally on **Windows 11 (`12` CPUs, Python `3.13.14`)** across Phase 7 verified benchmark scripts:

| Workload | Scope & Environment | Completed / Fail | Throughput | Mean / p50 / p95 / p99 Latency |
|---|---|---:|---:|---:|
| Call Ingestion (`benchmark_ingestion.py`) | `100` HTTP calls x `8` turns (SQLite TestClient) | `100 / 0` (`0%`) | `110.1 calls/s` | `9.08 / 8.69 / 10.39 / 20.82 ms` |
| Audio + Mock STT (`benchmark_transcription.py`) | `50` synthetic 3s WAVs (`16kHz`, mock provider) | `50 / 0` (`0%`) | `22.3 calls/s` | `44.76 / 44.55 / 60.89 / — ms` |
| Deterministic Eval (`benchmark_evaluation.py`) | `200` synthetic calls (SQLite) | `200 / 0` (`0%`) | `203.2 evals/s` | `4.92 / 4.87 / 5.59 / 6.24 ms` |
| Combined Mock (`benchmark_semantic.py`) | `16` curated conversations (SQLite, mocked LLM) | `16 / 0` | — | `5.24 ms` median |
| Live Groq Probe (`benchmark_semantic.py --live`) | Single call (`openai/gpt-oss-120b` live API) | `1 / 0` | — | `2649.33 ms` |
| Dashboard API (`benchmark_dashboard.py`) | `40` reqs `/overview` (SQLite, `25` seeded calls) | `40 / 0` (`0%`) | — | `11.72 / 10.97 / 16.84 / 18.76 ms` |
| Live Compose Async (`benchmark_async.py`) | `60` calls, `8` concurrent clients (`4` workers, PG16+Redis7) | `60 / 0` (`0%`) | `8.71 jobs/s` (`10.07/s` submit) | `84.61 / 36.84 / 401.66 / 433.98 ms` |

> **Dataset & Scale Disclaimer:** The `16`-conversation semantic dataset and local Compose throughput results measure single-host correctness and overhead only — they are **not** production validation and do **not** prove `100,000 calls/day` live LLM capacity.

### Explicit 100k Calls/Day Mathematical Sizing

- **Sustained & Burst Target:** `100,000 calls/day` = **`1.157 calls/sec`** sustained average (`~5.79 calls/sec` at `5x` burst).
- **LLM Concurrency Requirement:** At **`2.3s`** observed live LLM latency per call, sustaining `5.79 calls/sec` burst mathematically requires at least **`ceil(5.79 * 2.3) = 14` concurrent LLM requests** *before* operational headroom.
- **Additional Production Requirements:** Upstream Groq RPM/TPM quotas (plus retry multiplier), bounded retry amplification under provider throttling, queue backlog absorbency during outages, PostgreSQL connection/IOPS scaling, horizontal worker autoscaling, Prometheus/Alertmanager alerting, and selective deterministic triage so non-risky calls do not always incur full LLM latency.

---

## 5. Operations UI, Auth & Security Hardening (Phases 6–7)

```text
Browser (:8080) ──► Nginx dashboard container (security headers, no public /metrics)
                       ├── Static Vite SPA assets (/, /jobs, /violations, /infrastructure, /policies)
                       └── Reverse proxy /api/ & /health ──► FastAPI (:8000) + restrictive CORS
                                                                  │
                                 Protected across ALL /api/v1/* routes (except /auth/*):
                                 HMAC-SHA256 HttpOnly cookie + JTI logout revocation
                                 + login lockout (429) + Origin/Referer/X-CSRF-Token checks
                                                                  ▼
                                               PostgreSQL (minimized <=160c snippets) + Redis
```

1. **Consistent Endpoint Protection & TLS Startup Checks:** Public routes are strictly `/health*`, internal `/metrics`, and `/api/v1/dashboard/auth/*`. Every `/api/v1/*` call, turn, job, violation, policy, ops, and retry endpoint requires authenticated cookie session when enforced. `APP_ENV=production` fails startup unless `DEBUG=false`, `DASHBOARD_AUTH_REQUIRED=true`, strong non-default password (`>=12` chars), `>=32`-char distinct session secret, `DASHBOARD_COOKIE_SECURE=true`, and non-wildcard `CORS_ALLOWED_ORIGINS` are configured ([docker-compose.prod.yml](../docker-compose.prod.yml)).
2. **Auth Scope Notice:** Single-operator HMAC cookie auth is designed for demonstration/single-team operations; enterprise rollouts require OIDC/SSO and external TLS termination.
3. **Celery Prefork Isolation & Outbox Exhaustion Recovery:** Workers isolate DB engines and Redis clients per prefork child (`worker_process_init` / `worker_process_shutdown`), and exhausted `outbox_events` transition linked `EvaluationJob` rows cleanly to `failed` (`outbox_exhausted`).
