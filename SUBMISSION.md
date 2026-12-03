# Yubi Engineering Campus Challenge — Technical Submission

> **Status:** Phases 0–6 Complete (Domain Foundation, Audio Ingestion, Deterministic Rules, LLM-as-a-Judge, Distributed Async Queue, and Operations Dashboard UI).

## 1. Project & Team Overview

- **Project Name:** VoxGuard
- **Problem Statement:** Problem Statement 4 – AI Voice Agent Safety & Invariant Verification
- **Repository:** `yubi-voxguard`

## 2. Problem Understanding & Target Scale

- **Objective:** Continuously audit autonomous voice agents at a target scale of `100,000` daily calls (`1.157 calls/sec` sustained average, `5.79 calls/sec` at `5x` burst), combining sub-5ms deterministic policy checks with LLM semantic analysis without blocking ingestion APIs.
- **Phases 0–6 Completed:** FastAPI foundation, idempotent call ingestion, FFmpeg + Groq STT (`whisper-large-v3-turbo`), ReDoS-safe deterministic rules, hybrid LLM-as-a-Judge (`openai/gpt-oss-120b`), distributed PostgreSQL/Redis/Celery async orchestration, and Nginx-served React Operations Dashboard (`:8080`).

## 3. System Architecture

- **Production Infrastructure (`docker-compose.yml`):** Orchestrates `postgres:16-alpine` (internal network, persistent volume), `redis:7-alpine` (authenticated), Alembic `migrate` (`0001`–`0005`), non-root `api`, scalable JSON-only Celery `worker` pool, Beat `dispatcher`, and Nginx `dashboard` UI (`:8080`).
- **Transactional Outbox & Worker Safety:** `POST /api/v1/calls/{call_id}/evaluation-jobs` commits `EvaluationJob(queued)` and `OutboxEvent(pending)` atomically in PostgreSQL before Redis publish. Outbox exhaustion marks jobs `failed` (`outbox_exhausted`) for safe replay, and Celery workers initialize DB/Redis clients cleanly per prefork child.
- **Operations Dashboard & Auth:** React/TypeScript SPA provides 6 views (`Overview`, `Evaluation Jobs`, `Job Detail`, `Violations`, `Workers & Infra`, `Policies`) backed by `/api/v1/dashboard/*` with HMAC-SHA256 `HttpOnly` session cookies (`DASHBOARD_AUTH_REQUIRED`), restrictive CORS, and zero secrets or `localStorage` tokens. Non-local deployments require HTTPS with `DASHBOARD_COOKIE_SECURE=true`.
- **Delivery Semantics:** Provides **at-least-once delivery with idempotent execution** via atomic conditional DB job leases (`worker_id` + `lease_expires_at`) and unique `(call_id, idempotency_key)` constraints.

## 4. Safety Invariants & Verification Methodology

- **Authoritative State Machine:** Jobs follow DB-enforced transitions (`queued -> dispatched -> running -> completed | retrying | failed | cancelled`). Retryable LLM failures (`timeout`, `rate_limited`, `upstream_unavailable`) trigger exponential backoff; permanent failures fail fast; Beat sweeps recover crashed `running` worker leases.
- **Deterministic Primacy & Fail-Closed Guarantee:** Deterministic findings are persisted and linked on `evaluation_id` even when semantic evaluation fails or retries. Semantic errors yield `PARTIAL` (`score=0.0`), never `PASSED`.
- **Prompt & Data Hygiene:** Transcripts stay isolated in PostgreSQL and inside `<UNTRUSTED_TRANSCRIPT>` delimiters during LLM inference; Redis carries only `{job_id, correlation_id}`; dashboard findings minimize evidence to `<= 160`-char snippets and omit full transcripts.
- **Confidence Note:** `confidence` values in `[0.0, 1.0]` are bounded heuristic signals, not calibrated statistical probabilities.

## 5. Scalability & Throughput Results

- **Phase 5 Compose Load Test (`2` Celery workers x `4` concurrency, PostgreSQL 16 + Redis 7, `scripts/benchmark_async.py`):**
  - `100` concurrent async deterministic calls (`10` clients): **`100/100` completed (`0` failures)**, submit throughput `11.06 calls/sec`, worker completion **`9.83 jobs/sec`**, queue wait `p50=26.9 ms` (`p95=548.4 ms`), E2E latency `p50=51.2 ms` (`p95=781.6 ms`, `p99=863.8 ms`).
  - `2` live async `combined` Groq jobs (`openai/gpt-oss-120b`): **`2/2` completed**, E2E `p50=1248.9 ms` (`1.01 jobs/sec`).
- **Prior Local Baselines:** Call ingestion `287.7 calls/sec` (SQLite), Audio/mock STT `28.9 calls/sec`, Deterministic rule accuracy on adversarial set `P=1.0000, R=0.8571, F1=0.9231`, Combined semantic dataset (mocked LLM) `P=1.0000, R=1.0000, F1=1.0000`.

## 6. Tech Stack & Implementation Details

- - Python 3.13.14, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2.x, Alembic (`0001`–`0005`), PostgreSQL 16 (`psycopg` v3), Redis 7, Celery 5 (`celery[redis]`, JSON-only), `groq` SDK, FFmpeg, React 19, TypeScript, Vite 6, Nginx, Docker Compose, `pytest`, `vitest`, `ruff`, `mypy`.
- Operational endpoints: `/health/live`, `/health/ready` (DB + Redis + worker heartbeats), `/api/v1/ops/status`, and Prometheus `/metrics`.

## 7. Trade-offs, Bottlenecks & Future Work

- **100k Calls/Day Bottleneck:** While Postgres+Redis deterministic processing exceeds `5.79 calls/sec` (`5x` burst), full `combined` LLM judging (~1.25–2.32s/call) requires `>=12` concurrent LLM worker slots plus Groq RPM/TPM headroom (`~350 RPM` burst) or selective deterministic triage.
- **Auth Scope Note:** Dashboard HMAC cookie auth is a lightweight single-operator demo guard; enterprise deployments should front VoxGuard with OIDC/SSO + TLS (`DASHBOARD_COOKIE_SECURE=true`).

## 8. Setup & Reproduction Instructions

See [README.md](./README.md) for `docker compose up -d --build`, migrations, async job APIs, benchmarks, and `pytest` verification.
