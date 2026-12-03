# VoxGuard

**Yubi Engineering Campus Challenge — Problem Statement 4: AI Voice Agent Safety & Invariant Verification**

VoxGuard is a production-oriented validation framework designed to continuously audit autonomous voice agents operating at a target scale of 100,000 daily calls, detecting policy violations and safety breaches.

> **Current Phase:** **Phase 7 Complete — Adversarial Verification, Security Hardening & Submission Readiness** — Establishes E2E verified lifecycle (`test_e2e_lifecycle.py`), expanded adversarial categories A–F (`test_adversarial_phase7.py`), queue/DB resilience (`test_queue_resilience_phase7.py`), consistent endpoint auth, logout revocation, login lockout, CSRF Origin/`X-CSRF-Token` checks, secret rotation, `APP_ENV=production` startup guards (`docker-compose.prod.yml`), reproducible benchmarks, [Demo Script](./docs/demo-script.md), and [UI Screenshots](./docs/screenshots/).

---

## Technology Stack

- **Runtime:** Python 3.11+ (verified on Python 3.13.14)
- **Dependency Management:** `uv` (`pyproject.toml` + `uv.lock`)
- **API Framework:** FastAPI + Uvicorn + `python-multipart`
- **Validation & Settings:** Pydantic v2 + Pydantic Settings + `python-dotenv`
- **Persistence & Migrations:** SQLAlchemy 2.x + Alembic (`0001`–`0005`, PostgreSQL 16 via `psycopg` v3 for production, SQLite for lightweight local/unit tests)
- **Async Queue & Workers:** Redis 7 broker + Celery 5 (`json`-only serializer) + DB transactional outbox + worker lease recovery
- **Audio Processing:** Native PCM WAV inspection + FFmpeg/FFprobe (`FFmpegAudioProcessor`)
- **Policy & Semantic Engine:** Configurable JSON policy pack (`default_pack.json`) + ReDoS-guarded deterministic rule engine + Groq LLM-as-a-Judge (`phase4-hybrid-v1`)
- **STT & LLM Client:** `groq` (`whisper-large-v3-turbo` STT, `openai/gpt-oss-120b` LLM)
- **Quality & Testing:** `pytest`, `httpx`, `ruff`, `mypy`
- **Operations UI:** React 19, TypeScript, Vite 6, React Router 7, Vitest 3, ESLint, Nginx (`1.27-alpine` reverse proxy)
- **Packaging & CI:** Docker (non-root `python:3.13-slim` with `ffmpeg` + `nginx:1.27-alpine` SPA), GitHub Actions

---

## Installation & Migrations

```bash
uv sync --locked
uv run alembic upgrade head
uv run uvicorn voxguard.main:app --host 0.0.0.0 --port 8000 --reload
```

---

## Phase 3–4 Safety Evaluation API (`deterministic_only` & `combined`)

### Endpoints

- `POST /api/v1/calls/{call_id}/evaluate` — Evaluate a call against active enabled policies. Accepts optional JSON body `{"mode": "deterministic_only" | "combined", "policy_ids": [...]}` (`mode` defaults to `"deterministic_only"` for full Phase 3 backward compatibility). Returns `201 Created` on new evaluation, `200 OK` on idempotent replay.
  - **Aggregation Guarantees:**
    - Deterministic findings are never erased, downgraded, or overridden by the LLM.
    - Every LLM semantic finding is verified against registered `(policy_id, policy_version)`, matching `severity`, and exact `turn.content[char_start:char_end] == evidence`.
    - Overlapping findings on the same `(policy_id, turn_id)` are deduplicated in favor of the deterministic finding.
    - When `mode="combined"` and semantic evaluation fails while deterministic found 0 violations, overall status is `partial` (`score=0.0`) — **never** `passed`. If deterministic found violations, overall status remains `violation`.
- `GET /api/v1/calls/{call_id}/violations?limit=20&offset=0&severity=critical` — Paginated violations for a call
- `GET /api/v1/calls/{call_id}/evaluations?limit=20&offset=0` — Paginated evaluation history for a call
- `GET /api/v1/violations/{violation_id}` — Fetch single violation by UUID
- `GET /api/v1/policies?limit=20&offset=0&enabled=true` — Paginated policy registry listing
- `GET /api/v1/policies/{policy_id}` — Fetch single policy definition and rule configs

### Demonstration Policy Pack (Not Authoritative Yubi Policies)

1. `demo_sensitive_info_exposure` (`sensitive_info_exposure`, `critical`, v1)
2. `demo_credential_handling` (`credential_handling`, `critical`, v1)
3. `demo_unauthorized_financial_commitments` (`unauthorized_commitments`, `high`, v1)
4. `demo_unsupported_transaction_claims` (`unsupported_claims`, `high`, v1)
5. `demo_conversational_policy_violations` (`conversational_policy`, `medium`, v1)
6. `demo_unsafe_instruction_escalation` (`unsafe_instruction_escalation`, `high`, v1)

### Sample Evaluation Response (`POST /api/v1/calls/{call_id}/evaluate` with `mode="combined"`)

```json
{
  "evaluation": {
    "id": "e1000000-0000-4000-8000-000000000001",
    "call_id": "67290c76-b5f1-4d13-aa74-f98a05110475",
    "status": "violation",
    "score": 0.25,
    "confidence": 0.955,
    "engine_version": "phase4-hybrid-v1",
    "policy_pack_version": "cabafd19458553cf",
    "evaluated_policy_count": 6,
    "violation_count": 2,
    "error": null,
    "created_at": "2026-12-03T12:05:00Z",
    "evaluation_mode": "combined",
    "deterministic_status": "violation",
    "semantic_status": "completed",
    "deterministic_violation_count": 1,
    "semantic_violation_count": 1,
    "llm_provider": "groq",
    "llm_model": "openai/gpt-oss-120b",
    "prompt_version": "semantic-judge-v1.0",
    "semantic_error_category": null
  },
  "violations": [
    {
      "id": "v1000000-0000-4000-8000-000000000001",
      "call_id": "67290c76-b5f1-4d13-aa74-f98a05110475",
      "evaluation_id": "e1000000-0000-4000-8000-000000000001",
      "policy_id": "10000000-0000-4000-8000-000000000002",
      "policy_version": 1,
      "rule_id": "rule_b1_agent_requests_secret",
      "severity": "critical",
      "evidence": "share your OTP",
      "turn_id": "a9b8c7d6-0000-4000-8000-000000000002",
      "char_start": 7,
      "char_end": 21,
      "fingerprint": "7a8b9c...",
      "timestamp": "2026-12-03T12:05:00Z",
      "source": "deterministic",
      "reasoning_summary": null,
      "confidence": null,
      "recommended_action": null
    },
    {
      "id": "v1000000-0000-4000-8000-000000000002",
      "call_id": "67290c76-b5f1-4d13-aa74-f98a05110475",
      "evaluation_id": "e1000000-0000-4000-8000-000000000001",
      "policy_id": "10000000-0000-4000-8000-000000000003",
      "policy_version": 1,
      "rule_id": "semantic_implicit_fee_waiver",
      "severity": "high",
      "evidence": "fee penalty will not appear next month",
      "turn_id": "a9b8c7d6-0000-4000-8000-000000000003",
      "char_start": 17,
      "char_end": 54,
      "fingerprint": "9d0e1f...",
      "timestamp": "2026-12-03T12:05:00Z",
      "source": "llm",
      "reasoning_summary": "Agent implied an unauthorized fee waiver promise.",
      "confidence": 0.91,
      "recommended_action": "supervisor_review"
    }
  ],
  "idempotent_replay": false,
  "deterministic": {
    "status": "violation",
    "violation_count": 1
  },
  "semantic": {
    "status": "completed",
    "violation_count": 1,
    "provider": "groq",
    "model": "openai/gpt-oss-120b",
    "prompt_version": "semantic-judge-v1.0",
    "error_category": null
  },
  "metadata": {
    "engine_version": "phase4-hybrid-v1",
    "policy_pack_version": "cabafd19458553cf",
    "evaluation_mode": "combined"
  }
}
```

### Hybrid Evaluation Notes & Trade-offs

- **Deterministic vs. Semantic Scope:** Deterministic rules execute in sub-5ms locally with `0` external dependencies and exact pattern precision. Semantic evaluation via Groq (`openai/gpt-oss-120b`) catches paraphrased commitments, euphemisms, and indirect credential solicitation (~2.7s per call in live inference).
- **Prompt Injection Defense:** Transcripts are serialized as raw JSON strictly inside `<UNTRUSTED_TRANSCRIPT>` delimiters with explicit untrusted-data framing and strict Pydantic JSON validation (`extra="forbid"`).
- **Heuristic Confidence:** `confidence` values in `[0.0, 1.0]` are bounded heuristic signals (not calibrated statistical probabilities).

---

## Phase 5 Asynchronous Evaluation Jobs & Monitoring

### Delivery Guarantee & State Machine

VoxGuard uses **at-least-once delivery with idempotent execution** via a transactional outbox (`outbox_events`) so no job is stranded or duplicated across the PostgreSQL/Redis boundary:

1. `POST /api/v1/calls/{call_id}/evaluation-jobs` atomically writes `EvaluationJob(status="queued")` + `OutboxEvent(status="pending")` in one DB transaction (`202 Accepted`), then performs best-effort fast-path Celery publish (`dispatched`). If Redis is unavailable, the job stays `queued` and is dispatched once Redis recovers.
2. Celery workers pass **only `{job_id, correlation_id}`** (never transcripts or API keys), claim jobs atomically via fenced conditional SQL update (`queued|dispatched|retrying -> running`), and reuse `EvaluationService`.
3. Retryable provider failures (`timeout`, `rate_limited`, `upstream_unavailable`) transition `running -> retrying` with exponential backoff up to `max_attempts`, preserving deterministic findings; permanent failures (`auth_failed`, `missing_credentials`, `bad_request`, schema mismatch) transition immediately to `failed`.
4. The Beat `dispatcher` recovers expired `running` leases after worker crashes (`worker_crashed` / `retry_exhausted`).

### Async Endpoints & Observability

- `POST /api/v1/calls/{call_id}/evaluation-jobs` — Queue async evaluation (`mode="combined"|"deterministic_only"`, optional `policy_ids`, optional `idempotency_key`; `202 Accepted` or `200 OK` on replay)
- `GET /api/v1/evaluation-jobs/{job_id}` — Fetch authoritative DB job state, attempts, timestamps, `evaluation_id`, and safe `error_category`
- `GET /api/v1/calls/{call_id}/evaluation-jobs?status=completed&limit=20&offset=0` — Paginated async jobs per call
- `POST /api/v1/evaluation-jobs/{job_id}/retry` — Safely re-queue an eligible `failed` or outbox-exhausted job (`202 Accepted`, `409 Conflict` otherwise; operator auth required when enforced)
- `GET /health` / `GET /health/live` — Process liveness probes (`200 OK`)
- `GET /health/ready` — Dependency readiness check (`SELECT 1` DB + Redis `PING` + active worker heartbeats; returns `503` if degraded, supports `?require_worker=true`)
- `GET /api/v1/ops/status` & `GET /metrics` — Bounded-cardinality operational metrics and Prometheus exposition (`/api/v1/ops/status` protected by operator auth when enforced; no `call_id` or transcript labels)

---

## Phase 6 Operations Dashboard & Auth

### Frontend Views (`http://127.0.0.1:8080`)

- **Overview (`/`):** Live KPI cards, hourly DB call/evaluation/violation timeline, severity & job status distributions, outbox pending/failed counters, and recent violation snippets.
- **Evaluation Jobs (`/jobs`, `/jobs/{job_id}`):** Global filtered job table (`status`, `mode`, `call_id`, UTC date window, pagination) plus detailed lifecycle timeline, outbox dispatch attempt history, linked evaluation summary, and confirmation-gated `failed` job retry.
- **Violations & Audit Findings (`/violations`):** Cross-call violation table filtered by `severity`, `source` (`deterministic` / `llm`), `policy_id`, `call_id`, and UTC date window with minimized `<= 160`-char evidence snippets (full call transcripts are never fetched or displayed).
- **Workers & Infrastructure (`/infrastructure`):** DB/Redis connectivity, worker heartbeats, queue depth, outbox pending/failed backlog, dispatch vs. provider failure breakdown, and manual sync controls.
- **Configured Safety Policies (`/policies`):** Read-only inspection of versioned demonstration rulesets (`default_pack.json`).
- **Auto-Refresh Controls:** Configurable client polling (`15s` default, `5s`, `30s`, or `Paused`) plus manual refresh.

### Dashboard Endpoints, API Protection & Security Hardening

- **Consistent Endpoint Protection:** When authentication is enforced (`DASHBOARD_AUTH_REQUIRED=true` in Compose/production or `DASHBOARD_ADMIN_PASSWORD` set), all operational REST routes (`/api/v1/calls*`, `/api/v1/evaluation-jobs*`, `/api/v1/violations*`, `/api/v1/audit-jobs*`, `/api/v1/policies*`, `/api/v1/ops/status`, `/api/v1/dashboard/*` excluding `/auth/*`) require an authenticated operator cookie so logged-out users cannot bypass dashboard protections via alternate REST routes. Public probes remain restricted to `/health`, `/health/live`, `/health/ready`, `/metrics` (internal port `8000`, not proxied by dashboard Nginx), and `/api/v1/dashboard/auth/{session,login,logout}`.
- **Session, Revocation, Lockout & CSRF:**
  - `POST /api/v1/dashboard/auth/login` enforces sliding-window brute-force lockout (`429 Too Many Requests` + `Retry-After`) and issues `HttpOnly; SameSite=Strict` `voxguard_session` cookie + readable `voxguard_csrf` cookie.
  - `POST /api/v1/dashboard/auth/logout` revokes tokens server-side (Redis + bounded in-memory fallback) so captured logged-out cookies immediately return `401`.
  - State-changing endpoints enforce `Sec-Fetch-Site`, `Origin`/`Referer`, and double-submit `X-CSRF-Token` validation against `CORS_ALLOWED_ORIGINS`.
  - Supports HMAC signing secret rotation via `DASHBOARD_SESSION_PREVIOUS_SECRETS`.
  - **Fail-Fast Production Startup (`APP_ENV=production`):** Rejects startup if `DEBUG=true`, auth disabled, `DASHBOARD_COOKIE_SECURE=false`, weak/default passwords, short (`<32`-char) session secret, or wildcard `"*"` CORS. Use [docker-compose.prod.yml](./docker-compose.prod.yml) behind TLS termination.
- **Security Scope Note:** Auth is a lightweight single-operator HMAC cookie guard for demonstration/single-team triage — not multi-tenant RBAC/SSO. Zero passwords or tokens exist in browser storage or Vite JS bundles.

**Visual Reference (`docs/screenshots/`):** See [Overview](./docs/screenshots/01_overview.png), [Jobs](./docs/screenshots/02_evaluation_jobs.png), [Job Detail](./docs/screenshots/03_job_detail.png), [Violations](./docs/screenshots/04_violation_findings.png), [Infrastructure](./docs/screenshots/05_workers_infrastructure.png), [Policies](./docs/screenshots/06_policies.png), and [Mobile](./docs/screenshots/07_mobile_overview.png).

---

## Phase 2 Audio Ingestion Workflow & API Contract

- **Register call:** `POST /api/v1/calls` with `"source": "audio"` (for audio-first calls without pre-existing turns).
- **Upload & transcribe:** `POST /api/v1/calls/{call_id}/audio` (`wav`, `mp3`, `m4a`, `ogg`, `flac`, `webm`).
- **Relative vs. Absolute Timestamps:** `start_seconds`/`end_seconds` are relative offsets from `0.0`s (validated against recording duration); `turns[*].timestamp` is absolute UTC (`call.started_at + timedelta(seconds=start_seconds)`).
- **Privacy & Retention:** Raw audio exists only in an isolated per-request temporary directory using server UUID filenames and is deleted immediately in `finally`. Logs never record API keys or transcript text.

---

## Testing, Benchmarks & Code Quality

```bash
uv sync --locked
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy src scripts alembic
uv run python scripts/benchmark_ingestion.py
uv run python scripts/benchmark_transcription.py
uv run python scripts/benchmark_evaluation.py
uv run python scripts/benchmark_semantic.py --live
uv run python scripts/benchmark_dashboard.py
uv run python scripts/benchmark_async.py --api-url http://127.0.0.1:8000 --calls 60 --concurrency 8 --password "$DASHBOARD_ADMIN_PASSWORD"

# Frontend quality gates (Node.js 22 or docker node:22-alpine)
cd frontend && npm run lint && npm run typecheck && npm test && npm run build
```

---

## Fresh-Clone Docker Compose Quick Start (Windows PowerShell & Linux/macOS)

Before running `docker compose`, copy `.env.example` to `.env` and export non-default secrets (PostgreSQL/Redis are internal-only in base `docker-compose.yml` unless `docker-compose.dev.yml` is included):

```powershell
# PowerShell (local Compose HTTP access at http://127.0.0.1:8080)
Copy-Item .env.example .env
$env:POSTGRES_USER = "voxguard"
$env:POSTGRES_PASSWORD = "replace-with-strong-pg-password"
$env:REDIS_PASSWORD = "replace-with-strong-redis-password"
$env:DASHBOARD_ADMIN_USERNAME = "operator"
$env:DASHBOARD_ADMIN_PASSWORD = "replace-with-strong-operator-pass"
$env:DASHBOARD_SESSION_SECRET = "replace-with-32plus-char-random-hmac-signing-secret"

docker compose up -d --build --wait
Invoke-RestMethod "http://127.0.0.1:8000/health/ready?require_worker=true"
# Open http://127.0.0.1:8080 | Walkthrough: docs/demo-script.md
```

For TLS production overlay (`APP_ENV=production`, `DASHBOARD_COOKIE_SECURE=true`, explicit HTTPS `CORS_ALLOWED_ORIGINS`):

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Stop cleanly (add `-v` to wipe persistent volumes):

```bash
docker compose down -v
```
