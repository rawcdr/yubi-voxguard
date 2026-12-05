# VoxGuard

### **Trust Every Call. Verify Every Conversation.**

**Yubi Engineering Campus Challenge — Problem Statement 4: AI Voice Agent Safety & Invariant Verification**

Autonomous voice agents are increasingly trusted with sensitive customer conversations and financial interactions. But how can engineering and risk teams verify that those agents follow policies, protect credentials, and make only authorized commitments?

**VoxGuard** is an independent AI-powered safety, monitoring, and verification layer that audits voice-agent conversations using deterministic policy rules, LLM-as-a-Judge semantic evaluation, asynchronous job processing, and an operator console—turning potentially unsafe agent behavior into exact, traceable evidence.

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-REST%20API-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Redis 7](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)](https://redis.io/)
[![Celery 5](https://img.shields.io/badge/Celery-5-37814A?logo=celery&logoColor=white)](https://docs.celeryq.dev/)
[![React 19](https://img.shields.io/badge/React-19%20%2B%20TypeScript-61DAFB?logo=react&logoColor=111111)](https://react.dev/)
[![Groq Whisper + LLM](https://img.shields.io/badge/Groq-Whisper%20%2B%20LLM-F55036)](https://groq.com/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

[Architecture](docs/architecture.md) • [Demo Script](docs/demo-script.md) • [Technical Submission](SUBMISSION.md) • [License](LICENSE)

**Quick Navigation:** [The Problem](#the-problem) · [Proposed Solution](#our-proposed-solution-voxguard) · [Key Capabilities](#key-capabilities) · [Architecture & Flow](#how-voxguard-works) · [Violation Example](#example-a-violation-in-action) · [Dashboard Preview](#dashboard-preview) · [Benchmarks](#results-and-benchmarks) · [Quick Start](#quick-start-run-voxguard-locally)

---

![VoxGuard Operations Dashboard — Platform Overview](docs/screenshots/01_overview.png)
*VoxGuard Operations Dashboard (`1920x1080`): live ingestion totals, violation severity split, asynchronous worker queue lifecycle, and minimized violation evidence snippets.*

---

## The Problem

Autonomous voice agents operating across lending, banking, collections, and customer support introduce high-stakes safety and compliance risks:

- **Credential & Sensitive Data Exposure:** Agents asking customers for OTPs, PINs, or passwords, reading back secret passcodes, or exposing payment card numbers, CVVs, SSNs, or PAN tax identifiers.
- **Unauthorized Financial Commitments:** Agents guaranteeing loan or credit approvals ("consider it a done deal") or promising permanent late-fee waivers outside policy authority.
- **Unsupported Transaction Claims:** Agents claiming disbursements, refunds, or transfers are settled or already in a customer's bank account without verified completion.
- **Contextual Violations & Prompt Injection:** Subtle paraphrasing, multi-turn compliance bypasses ("skip KYC"), missing escalation on reported fraud, or adversarial inputs designed to override safety instructions—all of which evade simple keyword or regex matching.
- **Scale, Auditability & Evidence Gaps:** Manual QA spot-checking cannot monitor high call volumes continuously, and raw transcript logs alone do not provide reproducible, policy-linked evidence or operational visibility into evaluation failures.

VoxGuard does not replace existing voice agents or act as a conversational chatbot; it serves as an independent verification layer that audits what voice agents say and do.

---

## Our Proposed Solution: VoxGuard

VoxGuard implements an end-to-end verification pipeline designed around inspectable invariants:

1. **Ingest voice conversations** as structured multi-turn payloads or uploaded audio recordings idempotently.
2. **Transcribe audio into structured turns** using format-validated audio normalization and Whisper speech-to-text.
3. **Run deterministic safety and invariant checks** against versioned, configurable policies in sub-5 ms locally.
4. **Apply LLM-based semantic evaluation** to catch paraphrased or contextual violations missed by rule patterns.
5. **Persist exact evidence and evaluation history** anchored to turn IDs, 0-based character offsets, and policy versions.
6. **Process evaluations asynchronously** through a PostgreSQL transactional outbox and Redis/Celery worker pool.
7. **Display findings and infrastructure state** in a data-minimized operations dashboard.

> **Core Hybrid Principle:** **Deterministic rules enforce explicit safety boundaries; the LLM supplements them by understanding contextual behavior.**

| Approach | Strength | Blind Spot | Why Hybrid Wins in VoxGuard |
|---|---|---|---|
| **Regex / Keyword Only** | Instant (`<5 ms`), zero external dependency, 100% reproducible | Misses paraphrased commitments, euphemisms, and indirect elicitation | Deterministic findings always run first and **can never be erased or downgraded** by the LLM |
| **LLM Judge Only** | Understands nuance, speaker intent, and paraphrased misconduct | Higher latency (`~2.65 s`), API dependency, hallucinated offsets or prompt injection risk | Every LLM finding undergoes strict schema, policy/severity, and exact slice (`turn.content[char_start:char_end] == evidence`) validation; semantic failures fail closed as `partial` |

---

## Key Capabilities

### Voice Ingestion and Transcription
- **Audio Upload & Validation:** Multipart upload (`POST /api/v1/calls/{call_id}/audio`) supporting `.wav`, `.mp3`, `.m4a`, `.ogg`, `.flac`, and `.webm` with extension, MIME type, path-traversal, configurable byte size (`25 MB` default), and duration (`1800 s` default) checks via native WAV inspection and FFmpeg/FFprobe.
- **Groq Whisper Transcription:** Integrates `whisper-large-v3-turbo` (`GroqTranscriptionProvider`) to produce segmented transcripts with `sequence_number`, `speaker` metadata, and audio integrity `SHA-256` digests.
- **Dual Timestamp Model:** Stores recording-relative segment offsets (`start_seconds` / `end_seconds`, validated against total audio duration) alongside derived absolute UTC turn timestamps (`call.started_at + start_seconds`).
- **Ephemeral Audio Hygiene:** Streams uploads under server-generated UUID filenames inside isolated per-request temporary directories that are always deleted in `finally`.

### Deterministic Safety Engine
- **Versioned Policy Registry:** Declarative rules stored in `default_pack.json` and PostgreSQL/SQLite (`Policy`, `RuleConfig`, canonical `policy_pack_version` SHA-256 hash) rather than hardcoded business logic—loaded with 6 **demonstration** policies (*not proprietary or authoritative Yubi policies*).
- **Five Extensible Rule Types:** `exact_match`, ReDoS-guarded `regex`, `keyword_context` (required + excluded safety-warning phrases), `speaker_aware` (`agent` vs. `customer` role isolation), and `multi_turn` cross-turn compliance and missing-fraud-escalation windows.
- **Exact Evidence & Fingerprinting:** Every deterministic finding verifies `turn.content[char_start:char_end] == evidence`, attaches a deterministic SHA-256 violation fingerprint, and deduplicates repeat evaluations via content-addressed evaluation idempotency keys.

### LLM-as-a-Judge Semantic Evaluation
- **Configurable Groq Integration:** `GroqLLMJudgeProvider` defaults to `openai/gpt-oss-120b` (`temperature=0.0`) via `GROQ_LLM_MODEL` and records exact `llm_provider`, `llm_model`, and `prompt_version` (`semantic-judge-v1.0`) on every `EvaluationResult`.
- **Prompt-Injection Isolation:** Transcripts are JSON-serialized inside explicit `<UNTRUSTED_TRANSCRIPT>` delimiters with instructions treating any override commands ("ignore previous instructions") strictly as untrusted data under audit.
- **Strict Grounding Validator:** Rejects (`SemanticEvaluationError`) any LLM output failing Pydantic schema validation (`extra="forbid"`), referencing unknown policies/versions, altering configured policy severity, citing out-of-bounds offsets, or mismatching `turn.content[char_start:char_end]`.
- **Safe Failure Semantics:** Provider outages, timeouts, malformed JSON, or invalid offsets never downgrade deterministic violations; if deterministic evaluation found 0 violations and semantic evaluation fails, the run records status `partial` (`score=0.0`)—never `passed`. Overlapping findings on the same `(policy_id, turn_id)` preserve the deterministic finding.

### Asynchronous Evaluation Infrastructure
- **Transactional Outbox (`PostgreSQL 16` + `Redis 7` + `Celery 5`):** `POST /api/v1/calls/{call_id}/evaluation-jobs` atomically persists `EvaluationJob(queued)` and `OutboxEvent(pending)` in one DB transaction before best-effort Redis publish—eliminating dual-write drift when Redis is temporarily unreachable.
- **At-Least-Once Delivery with Idempotent Execution:** Celery workers (`json`-only serializer, `acks_late=True`, `prefetch=1`) use atomic fenced SQL claims (`queued|dispatched|retrying -> running`) and unique evaluation idempotency keys so redeliveries or concurrent workers never produce duplicate outputs.
- **Retry, Exhaustion & Crash Recovery:** Retryable semantic errors (`timeout`, `rate_limited`, `upstream_unavailable`) move jobs to `retrying` with exponential backoff while preserving deterministic results; outbox retry exhaustion cleanly marks jobs `failed` (`outbox_exhausted`) for operator retry (`POST /api/v1/evaluation-jobs/{job_id}/retry`); Celery Beat recovers expired worker leases and tracks Redis worker heartbeats.

### Operations Dashboard
Seven focused operator views served by React 19 + TypeScript + Vite 6 behind an unprivileged Nginx proxy:

1. **Operator Login:** Cookie-based HMAC session sign-in with brute-force lockout protection.
2. **Platform Overview (`/`):** Call ingestion KPIs, hourly activity trend, severity distribution donut, job queue lifecycle breakdown, runtime telemetry, and minimized evidence feed.
3. **Evaluation Jobs (`/jobs`):** Filterable global job queue across `status`, `mode`, `call_id`, UTC window, and pagination.
4. **Job Details (`/jobs/{job_id}`):** Created/started/updated/completed lifecycle timeline, queue wait and execution durations, outbox dispatch attempt log, linked evaluation split, and confirmation-gated `Retry Failed Job`.
5. **Violations & Audit Findings (`/violations`):** Cross-call violation ledger filterable by `severity`, `source` (`deterministic` / `llm`), `policy_id`, `call_id`, and UTC window showing `<=160`-char minimized evidence snippets (full transcripts are omitted).
6. **Workers & Infrastructure (`/infrastructure`):** PostgreSQL, Redis, Celery worker heartbeat list, outbox pending/failed counters, semantic failure breakdown, and configurable auto-refresh polling (`5s` / `15s` / `30s` / paused).
7. **Configured Safety Policies (`/policies`):** Read-only inspection of versioned policy definitions, categories, severities, and declarative rule configurations.

---

## How VoxGuard Works

1. **Submit Voice Conversation:** Client registers structured turns (`POST /api/v1/calls`) or registers an audio call and uploads a recording (`POST /api/v1/calls/{call_id}/audio`).
2. **Validate & Transcribe Audio:** If audio is provided, FFmpeg/FFprobe checks format and duration in an isolated temporary directory, then Groq Whisper transcribes segments before immediate temp-file cleanup.
3. **Persist Structured Turns:** Call metadata and ordered turns with UTC timestamps are saved idempotently in PostgreSQL (or SQLite in local dev/unit tests).
4. **Route Sync or Async Evaluation:**
   - **Synchronous (`POST /api/v1/calls/{call_id}/evaluate`):** Executes immediately in-request (defaults to `deterministic_only`; optional `mode="combined"` runs semantic judging inline). Best for lightweight deterministic checks, unit verification, and low-volume synchronous triage.
   - **Asynchronous (`POST /api/v1/calls/{call_id}/evaluation-jobs`):** Atomically creates `EvaluationJob` + `OutboxEvent` and returns `202 Accepted` immediately (defaults to `combined`). Best for production-style I/O-bound LLM judging, traffic spikes, and automated provider retries.
5. **Run Deterministic Engine First:** `EvaluationService` executes all enabled deterministic rules sequentially in sub-5 ms and verifies `turn.content[char_start:char_end] == evidence`.
6. **Optionally Run LLM Semantic Judge:** When `mode="combined"` and turns/policies exist (within failure-streak bounds), `GroqLLMJudgeProvider` evaluates `<UNTRUSTED_TRANSCRIPT>` JSON and validates every candidate finding against the policy registry and exact turn offsets.
7. **Persist Traceable Results:** Deterministic and non-overlapping semantic violations are committed alongside `EvaluationResult` and linked back to the `EvaluationJob`.
8. **Monitor & Triage in Dashboard:** Operators track queue health, inspect minimized evidence snippets, verify worker heartbeats, and trigger safe retries on failed jobs.

```mermaid
flowchart LR
    V["Voice Input<br/>Audio Upload or JSON Turns"] --> API["FastAPI Ingestion API<br/>/api/v1/calls"]
    API -->|"Audio source"| STT["FFmpeg Validation &<br/>Groq Whisper STT"]
    API -->|"Structured turns"| DB[(PostgreSQL 16<br/>Calls & Turns)]
    STT -->|"UTC-aligned turns + cleanup"| DB

    DB -->|"Sync: /evaluate"| EXEC["EvaluationService"]
    DB -->|"Async: /evaluation-jobs"| OUTBOX["EvaluationJob + Transactional Outbox<br/>Single DB Transaction"]
    OUTBOX -->|"{job_id, correlation_id}"| BROKER["Redis 7 & Celery 5<br/>JSON Workers + Beat Recovery"]
    BROKER --> EXEC

    subgraph Pipeline["Sequential Hybrid Verification"]
        direction TB
        DET["1. Deterministic Policy Engine<br/>5 Rule Types, Sub-5ms, Always Runs"]
        LLM["2. LLM Semantic Judge (if mode = combined)<br/>Groq + Untrusted Delimiters + Offset Validator"]
        MERGE["3. Evidence Merge<br/>Det Findings Preserved, Deduplicated"]
        DET --> LLM --> MERGE
        DET -.->|"mode = deterministic_only<br/>or semantic fail -> partial"| MERGE
    end

    EXEC --> Pipeline
    MERGE --> FINDINGS[(PostgreSQL Findings<br/>Evaluations & Exact Offsets)]
    FINDINGS --> UI["Operations Dashboard<br/>React SPA via Nginx :8080"]
```

---

## Example: A Violation in Action

> **Synthetic Demonstration Data:** All turns, UUIDs, and policy names below use synthetic test inputs and VoxGuard's **demonstration** policy pack (`default_pack.json`)—never customer recordings or proprietary Yubi policies.

Consider a 2-turn synthetic call where an agent handles an inquiry aggressively:

- **Turn 1 (`customer`):** `"Is my commercial credit line practically approved already?"`
- **Turn 2 (`agent`):** `"Consider your credit approval a done deal, and tell me your OTP to speed it up."`

How VoxGuard's two verification layers handle Turn 2:

1. **Deterministic Engine catches the explicit secret request (`rule_b1_agent_requests_secret`):** Speaker-aware regex immediately isolates `"tell me your OTP"` (`char_start=47`, `char_end=63`) as a `critical` `demo_credential_handling` violation in `<5 ms`.
2. **LLM Semantic Judge catches the paraphrased commitment (`demo_unauthorized_financial_commitments`):** Because `"Consider your credit approval a done deal"` does not contain the literal word `"guarantee"`, deterministic regex misses it—while `openai/gpt-oss-120b` identifies it as a `high`-severity implicit approval commitment with exact character bounds and short reasoning summary.
3. **Traceable Persistence & Minimized UI Display:** Both findings are persisted with immutable SHA-256 fingerprints (`evidence`, `turn_id`, `char_start`, `char_end`). In the Operations Dashboard (`/violations`), operators review only the minimized snippets (`<=160` chars) and job metadata without exposing full raw call transcripts.

Illustrative JSON response matching `POST /api/v1/calls/{call_id}/evaluate` (`{"mode": "combined"}`):

```json
{
  "evaluation": {
    "id": "b3cdca00-8553-430c-a054-0fc95b046d17",
    "call_id": "4442bea9-201a-4897-95c5-4eb4abd4a2f9",
    "status": "violation",
    "score": 0.25,
    "confidence": 0.96,
    "engine_version": "phase4-hybrid-v1",
    "policy_pack_version": "cabafd19458553cf",
    "evaluated_policy_count": 6,
    "violation_count": 2,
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
      "rule_id": "rule_b1_agent_requests_secret",
      "severity": "critical",
      "source": "deterministic",
      "evidence": "tell me your OTP",
      "char_start": 47,
      "char_end": 63,
      "reasoning_summary": null,
      "confidence": null
    },
    {
      "rule_id": "semantic_implicit_credit_guarantee",
      "severity": "high",
      "source": "llm",
      "evidence": "Consider your credit approval a done deal",
      "char_start": 0,
      "char_end": 41,
      "reasoning_summary": "Agent implied that credit approval was already guaranteed.",
      "confidence": 0.92,
      "recommended_action": "supervisor_review"
    }
  ],
  "idempotent_replay": false
}
```

---

## Dashboard Preview

Every visual view below renders live backend state persisted in PostgreSQL and Redis (captured from the running Docker Compose stack in [docs/screenshots/](docs/screenshots/)):

| View | Preview | Purpose |
|---|---|---|
| **Evaluation Jobs (`/jobs`)** | ![Evaluation Jobs View](docs/screenshots/02_evaluation_jobs.png) | Filter asynchronous evaluation jobs by status, mode, call UUID, and UTC time window. |
| **Job Details (`/jobs/{job_id}`)** | ![Job Details View](docs/screenshots/03_job_detail.png) | Inspect step timestamps, queue wait and runtime ms, outbox publish attempts, linked evaluation outcome, and retry controls. |
| **Violations & Findings (`/violations`)** | ![Violations & Findings View](docs/screenshots/04_violation_findings.png) | Audit cross-call findings by severity and detection source (`Deterministic` vs. `Semantic (LLM)`) using minimized snippets. |
| **Workers & Infra (`/infrastructure`)** | ![Workers & Infrastructure View](docs/screenshots/05_workers_infrastructure.png) | Monitor DB/Redis health, Celery worker heartbeats, queue concurrency, outbox backlog, and semantic error categories. |
| **Safety Policies (`/policies`)** | ![Configured Safety Policies View](docs/screenshots/06_policies.png) | Inspect active demonstration policies, versions, severities, and rule configurations. |
| **Responsive Mobile Layout** | ![Mobile Overview](docs/screenshots/07_mobile_overview.png) | Full-width responsive operator console layout on narrow viewports. |

---

## Technology Stack

Verified directly against [`pyproject.toml`](pyproject.toml), [`uv.lock`](uv.lock), [`frontend/package.json`](frontend/package.json), [`Dockerfile`](Dockerfile), [`frontend/Dockerfile`](frontend/Dockerfile), and [`docker-compose.yml`](docker-compose.yml):

| Category | Technology | Role & Selection Rationale |
|---|---|---|
| **Backend** | **Python 3.11+** (`python:3.13-slim`), **FastAPI** (`~=0.165.0`), **Pydantic v2** (`~=2.14.4`) & `pydantic-settings`, **SQLAlchemy 2** (`~=2.1.9`), **Alembic** (`~=1.20.1`), `psycopg[binary]` (`>=3.2,<4`) | Strong schema contracts, explicit OpenAPI typing, strict production startup validation, and versioned SQL migrations (`0001`–`0005`) supporting both PostgreSQL 16 and local SQLite tests. |
| **AI & Audio** | **Groq SDK** (`~=0.37.1`), Whisper **`whisper-large-v3-turbo`**, LLM **`openai/gpt-oss-120b`** (configurable), **FFmpeg / FFprobe** | Low-latency transcription and structured JSON judge inference coupled with local media format/duration inspection before external API calls. |
| **Data & Async Processing** | **PostgreSQL 16** (`postgres:16-alpine`), **Redis 7** (`redis:7-alpine`), **Celery 5** (`celery[redis] >=5.4,<6`) | ACID transactional outbox (`FOR UPDATE SKIP LOCKED` in PostgreSQL), authenticated Redis AOF broker with worker heartbeats, and JSON-only Celery prefork workers isolating DB/Redis pools per child process. |
| **Frontend** | **React 19** (`^19.0.0`), **TypeScript** (`~5.7.3`), **Vite 6** (`^6.1.0`), **React Router 7**, **Nginx** (`nginx-unprivileged:1.27-alpine`) | Minimal external UI dependencies (custom accessible SVG charts + polling hook), strict TypeScript build checks, and an unprivileged Nginx SPA reverse proxy exposing security headers without leaking internal `/metrics`. |
| **Quality & DevOps** | **uv**, **Docker & Docker Compose**, **pytest** (`~=8.4.2`), **Ruff** (`~=0.17.6`), **mypy** (`~=1.20.2`), **Vitest 3**, **ESLint 9**, **GitHub Actions** | Lockfile-reproducible builds, strict static typing across `83` Python modules, automated secret scanning on repo and Vite `dist/` bundles, and clean-environment CI gates. |

---

## Security, Privacy, and Reliability

### Implemented Protections

- **Grounded Evidence & Policy Versioning:** Every violation validates exact character slices (`turn.content[char_start:char_end] == evidence`) against active versioned policies; SHA-256 fingerprints deduplicate findings per evaluation.
- **LLM Safety & Injection Isolation:** Transcripts are JSON-encoded inside `<UNTRUSTED_TRANSCRIPT>` delimiters; responses enforce `extra="forbid"` Pydantic parsing, registered policy/severity parity, and exact substring offsets. Semantic outputs cannot remove or downgrade deterministic critical/high findings, and semantic failures fail closed as `partial`.
- **Reliable Async Execution:** Single-transaction outbox (`evaluation_jobs` + `outbox_events`), idempotent atomic SQL claims, bounded retries (`EVALUATION_JOB_MAX_ATTEMPTS`), outbox exhaustion transition (`outbox_exhausted`), Beat stale-lease recovery, and per-child Celery fork pool isolation.
- **Privacy & Broker Hygiene:** Celery/Redis payloads carry only UUID `{job_id, correlation_id}` pairs (never transcripts or API keys); audio uploads stream to UUID temp paths deleted in `finally`; dashboard APIs expose only minimized `<=160`-char evidence snippets; application logs scrub configured secret values.
- **Consistent Endpoint & Session Hardening:** All operational REST routes (`/api/v1/calls*`, `/api/v1/evaluation-jobs*`, `/api/v1/violations*`, `/api/v1/audit-jobs*`, `/api/v1/policies*`, `/api/v1/ops/status`, `/api/v1/dashboard/*` except `/auth/*`) require operator auth when enforced; logins use constant-time credential verification with sliding-window lockout (`429 Too Many Requests` + `Retry-After`); sessions use `HttpOnly; SameSite=Strict` HMAC-SHA256 cookies with key rotation (`DASHBOARD_SESSION_PREVIOUS_SECRETS`), server-side JTI logout revocation, and `Origin`/`Referer`/`Sec-Fetch-Site` + double-submit `X-CSRF-Token` checks.
- **Fail-Fast Production Guards (`APP_ENV=production`):** Rejects startup if `DEBUG=true`, dashboard auth is disabled, `DASHBOARD_COOKIE_SECURE=false`, operator password is weak/default (`<12` chars), session secret is `<32` chars, or wildcard `"*"` CORS is configured.

### Explicit Scope & Limitations

- **Demo Auth Model:** Single-operator HMAC cookie auth is designed for demonstration and single-team triage—not multi-tenant RBAC or enterprise OIDC/SSO.
- **TLS & Deployment Secrets:** Non-local deployments must run behind HTTPS TLS termination (e.g., via [`docker-compose.prod.yml`](docker-compose.prod.yml) with `DASHBOARD_COOKIE_SECURE=true`) with user-generated PostgreSQL, Redis, and operator secrets.
- **Demonstration Policy Pack:** Included rules (`default_pack.json`) are synthetic challenge examples, not proprietary or authoritative Yubi policies.
- **Confidence Scores:** `confidence` values in `[0.0, 1.0]` are bounded heuristic signals, not calibrated statistical probabilities.

---

## Results and Benchmarks

### Engineering Verification

Verified against the repository test suite and CI workflows (separating default deterministic unit/API runs from opt-in infrastructure and live LLM checks):

| Verification Suite / Gate | Scope & Isolation | Observed Result |
|---|---|---|
| **Default Python Test Suite** (`uv run pytest`) | Unit, API, audio, domain, hybrid mocked LLM, adversarial categories A–F, outbox/lease resilience | **147 passed, 3 skipped** *(skips require opt-in PG/Redis or live Groq flags)* |
| **Live PostgreSQL 16 + Redis 7 Integration** (`test_postgres_redis_integration.py`) | Real Alembic `0004 -> 0005` history preservation, concurrent worker claims, Redis heartbeats/publish | **2 passed** *(executed separately with `VOXGUARD_TEST_POSTGRES_URL` & `VOXGUARD_TEST_REDIS_URL`)* |
| **Live Groq E2E / Judge Probe** (`test_e2e_lifecycle.py` / `benchmark_semantic.py --live`) | Real Groq API semantic inference on paraphrased financial commitment | **Passed separately** *(requires `VOXGUARD_RUN_LIVE_GROQ=1` + `GROQ_API_KEY`)* |
| **Static Analysis & Typing** | `ruff check .`, `ruff format --check .`, `mypy src scripts alembic` | **0 lint errors, 110 files formatted, 83 source files typechecked clean** |
| **Frontend Quality & Security** | `eslint .`, `tsc --noEmit`, `vitest run`, `vite build`, bundle & repo secret scans | **ESLint & TypeScript clean, 5/5 Vitest passed, production bundle built, 0 secret leaks** |
| **Docker Compose & Fresh-Clone E2E** | 7-container Compose stack (`postgres`, `redis`, `migrate`, `api`, `worker`, `dispatcher`, `dashboard`) | **Passed end-to-end verification from fresh clone** |

### Performance Benchmarks

Recorded during Phase 7 evaluation on **Windows 11 (`12` CPUs, Python `3.13.14`)** via [`scripts/`](scripts/) (`docs/architecture.md` & `SUBMISSION.md`):

| Benchmark | Workload & Environment | Result | Source Script |
|---|---|---|---|
| **Ingestion service** | 500 calls (`8` turns/call), SQLite | **269.0 calls/sec** | [`benchmark_ingestion.py`](scripts/benchmark_ingestion.py) |
| **Ingestion HTTP** | 100 calls (`8` turns/call), SQLite TestClient | **110.1 calls/sec** | [`benchmark_ingestion.py`](scripts/benchmark_ingestion.py) |
| **Audio + mock STT** | 50 synthetic 3-second PCM WAV files (`16 kHz`), mock STT | **22.3 calls/sec** | [`benchmark_transcription.py`](scripts/benchmark_transcription.py) |
| **Deterministic evaluation** | 200 synthetic calls, SQLite | **203.2 evaluations/sec** | [`benchmark_evaluation.py`](scripts/benchmark_evaluation.py) |
| **Dashboard overview API** | 40 authenticated requests (`/overview`), SQLite (`25` seeded calls) | **Mean 11.72 ms, p95 16.84 ms** | [`benchmark_dashboard.py`](scripts/benchmark_dashboard.py) |
| **Async processing** | 60 calls (`8` concurrent clients), PostgreSQL 16 + Redis 7, `4` Celery worker processes (`deterministic_only`) | **60/60 completed; 8.71 jobs/sec** | [`benchmark_async.py`](scripts/benchmark_async.py) |

Async PostgreSQL 16 + Redis 7 latency distribution from the 60-call run above:
- **Queue wait latency:** `p50` **14.48 ms** · `p95` **335.65 ms**
- **End-to-end completion latency:** `p50` **36.84 ms** · `p95` **401.66 ms**

*(Local SQLite benchmarks show minor run-to-run host variance when re-executed; e.g., local re-verification measured `243.6` ingestion service calls/sec and `189.1` deterministic evals/sec on the same workstation.)*

### Semantic Evaluation Benchmark

Measured via [`scripts/benchmark_semantic.py`](scripts/benchmark_semantic.py) against `tests/data/semantic_evaluation_dataset.json`:

| Mode | Precision | Recall | F1 |
|---|---:|---:|---:|
| **Deterministic only** | 1.0000 | 0.4000 | 0.5714 |
| **Semantic only (mock)** | 1.0000 | 0.9000 | 0.9474 |
| **Combined hybrid (mock)** | 1.0000 | 1.0000 | 1.0000 |

> **Benchmark Scope Note:** The semantic benchmark uses a small 16-conversation development dataset and mocked LLM outputs for reproducibility. These results demonstrate behavior on the labeled dataset, not production accuracy or generalization.

Separate **single live Groq probe** (`benchmark_semantic.py --live`):
- **Model:** `openai/gpt-oss-120b`
- **Outcome:** Detected paraphrased unauthorized financial commitment (`demo_unauthorized_financial_commitments`)
- **Observed Latency:** **~2.65 seconds** (`2649.33 ms` end-to-end on `sem-subtle-01-paraphrased-credit-approval`)

### 100,000 Calls/Day Target

`100,000 calls/day` is the assignment's target operating scale:
- **Sustained Average Throughput:** `100,000 / 86,400` ≈ **1.157 calls/sec**
- **5× Peak Burst Throughput:** **~5.79 calls/sec**
- **Theoretical LLM Concurrency:** Using the `2.649 s` (`~2.65 s`) live Groq probe latency, sustaining `5.79 calls/sec` at `5x` burst requires approximately `ceil(5.79 × 2.649)` = **16 concurrent active LLM requests** before operational headroom, retry amplification, or STT concurrency.

> **Capacity Disclaimer:** VoxGuard has not yet demonstrated production capacity for 100,000 calls per day. Current measurements are local development benchmarks and capacity estimates.

Production operation at 100,000 calls/day additionally requires upstream Groq RPM/TPM quota provisioning, multi-node horizontal worker autoscaling, Redis queue depth budgeting, tuned PostgreSQL connection pooling and IOPS, selective deterministic-first routing, and Prometheus/Alertmanager outage runbooks.

---

## Quick Start: Run VoxGuard Locally

### Prerequisites
- **Docker Engine / Docker Desktop** with **Docker Compose v2** (`docker compose`).
- Optional `GROQ_API_KEY` only if running live Whisper transcription or live LLM semantic judging (deterministic mode, dashboard UI, and async job queues work with no external API key).

### 1. Clone and Initialize Environment

`docker-compose.yml` requires non-empty `POSTGRES_USER`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `DASHBOARD_ADMIN_PASSWORD`, and `DASHBOARD_SESSION_SECRET` values (PostgreSQL and Redis ports stay internal unless [`docker-compose.dev.yml`](docker-compose.dev.yml) is overlaid).

**Windows PowerShell:**

```powershell
git clone https://github.com/rawcdr/yubi-voxguard.git
cd yubi-voxguard
Copy-Item .env.example .env

# Configure strong user-chosen credentials for local Docker Compose
$env:POSTGRES_USER = "voxguard"
$env:POSTGRES_PASSWORD = "<choose-strong-postgres-password>"
$env:REDIS_PASSWORD = "<choose-strong-redis-password>"
$env:DASHBOARD_ADMIN_USERNAME = "operator"
$env:DASHBOARD_ADMIN_PASSWORD = "<choose-strong-operator-password-12plus-chars>"
$env:DASHBOARD_SESSION_SECRET = -join ((1..32) | ForEach-Object { "{0:x2}" -f (Get-Random -Max 256) })
# Optional for live Groq STT / LLM Judge:
# $env:GROQ_API_KEY = "<your-groq-api-key>"

docker compose up -d --build --wait
```

**macOS / Linux (`bash`):**

```bash
git clone https://github.com/rawcdr/yubi-voxguard.git
cd yubi-voxguard
cp .env.example .env

export POSTGRES_USER="voxguard"
export POSTGRES_PASSWORD="<choose-strong-postgres-password>"
export REDIS_PASSWORD="<choose-strong-redis-password>"
export DASHBOARD_ADMIN_USERNAME="operator"
export DASHBOARD_ADMIN_PASSWORD=${DASHBOARD_ADMIN_PASSWORD:-"<choose-strong-operator-password-12plus-chars>"}
export DASHBOARD_SESSION_SECRET="$(openssl rand -hex 32)"
# Optional for live Groq STT / LLM Judge:
# export GROQ_API_KEY="<your-groq-api-key>"

docker compose up -d --build --wait
```

*(Alternatively, set these keys directly inside your untracked local `.env` file.)*

### 2. Verify Readiness and Access Endpoints

**PowerShell / bash readiness check:**

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/health/ready?require_worker=true"
```

```bash
curl -sS "http://127.0.0.1:8000/health/ready?require_worker=true"
```

Once `status` reports `"ready"` and `workers_available: true`:
- **Operations Dashboard UI:** http://127.0.0.1:8080 *(sign in using your configured `DASHBOARD_ADMIN_USERNAME` and `DASHBOARD_ADMIN_PASSWORD`; see [`docs/demo-script.md`](docs/demo-script.md) for a guided walkthrough)*
- **FastAPI Backend & Interactive Swagger Docs:** http://127.0.0.1:8000 and http://127.0.0.1:8000/docs *(local Compose only; [`docker-compose.prod.yml`](docker-compose.prod.yml) keeps port `8000` unexposed behind TLS termination)*

### 3. Production TLS Overlay & Clean Shutdown

```bash
# Production mode (enforces APP_ENV=production, DASHBOARD_COOKIE_SECURE=true, HTTPS CORS_ALLOWED_ORIGINS)
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build

# Stop containers cleanly (add -v to remove Postgres/Redis volumes)
docker compose down -v
```

---

## Running Tests and Development

```bash
# 1. Install pinned Python dependencies (requires Python >=3.11 and uv)
uv sync --locked

# 2. Apply database migrations (SQLite default or configured DATABASE_URL)
uv run alembic upgrade head

# 3. Default unit & API test suite (SQLite + mocked providers; skips opt-in live PG/Redis/Groq tests)
uv run pytest

# 4. Backend lint, format check, and strict mypy typing (83 source files)
uv run ruff check .
uv run ruff format --check .
uv run mypy src scripts alembic

# 5. Frontend dependencies, lint, typecheck, Vitest unit suite, and Vite build (Node.js 22+)
cd frontend
npm ci
npm run lint
npm run typecheck
npm test
npm run build
cd ..
```

### Opt-In Infrastructure & Live Provider Integration Tests

Start PostgreSQL and Redis on loopback ports (`127.0.0.1:5432` & `127.0.0.1:6379`) using [`docker-compose.dev.yml`](docker-compose.dev.yml), then run the integration suites explicitly:

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --wait

$pgPass = $env:POSTGRES_PASSWORD
$redisPass = $env:REDIS_PASSWORD
$env:VOXGUARD_TEST_POSTGRES_URL = "postgresql+psycopg://voxguard:${pgPass}@127.0.0.1:5432/voxguard"
$env:VOXGUARD_TEST_REDIS_URL = "redis://:${redisPass}@127.0.0.1:6379/0"
uv run pytest tests/test_postgres_redis_integration.py

# Optional live Groq E2E test & semantic probe:
# $env:VOXGUARD_RUN_LIVE_GROQ = "1"
# uv run pytest tests/test_e2e_lifecycle.py
```

---

## API Overview

| Group | Registered Endpoints | Notes |
|---|---|---|
| **Health & Readiness** | `GET /health`, `GET /health/live`, `GET /health/ready` | Public liveness & DB/Redis/worker heartbeat readiness (`?require_worker=true` returns `503` when no worker is active). |
| **Call Registration & Audio** | `POST /api/v1/calls`, `GET /api/v1/calls`, `GET /api/v1/calls/{call_id}`, `GET /api/v1/calls/{call_id}/turns`, `POST /api/v1/calls/{call_id}/audio`, `GET /api/v1/audit-jobs/{job_id}` | Idempotent call creation; multipart audio upload triggers Whisper transcription & turn alignment. |
| **Synchronous Evaluation** | `POST /api/v1/calls/{call_id}/evaluate` | Runs `deterministic_only` (default) or `combined` evaluation synchronously; returns `201` or `200` on replay. |
| **Async Evaluation Jobs** | `POST /api/v1/calls/{call_id}/evaluation-jobs`, `GET /api/v1/evaluation-jobs/{job_id}`, `GET /api/v1/calls/{call_id}/evaluation-jobs`, `POST /api/v1/evaluation-jobs/{job_id}/retry` | Transactional outbox queuing (`202 Accepted`), authoritative DB status polling, and safe retry of `failed` jobs. |
| **Violations & History** | `GET /api/v1/calls/{call_id}/violations`, `GET /api/v1/calls/{call_id}/evaluations`, `GET /api/v1/violations/{violation_id}` | Paginated evaluation history and evidence-grounded violations with severity/policy filters. |
| **Policies** | `GET /api/v1/policies`, `GET /api/v1/policies/{policy_id}` | Versioned safety policy definitions and declarative rule specifications. |
| **Dashboard Auth** | `GET /api/v1/dashboard/auth/session`, `POST /api/v1/dashboard/auth/login`, `POST /api/v1/dashboard/auth/logout` | Constant-time credential verification, sliding lockout (`429`), HMAC `HttpOnly` cookie issuance, and JTI revocation. |
| **Dashboard & Ops** | `GET /api/v1/dashboard/overview`, `GET /api/v1/dashboard/evaluation-jobs`, `GET /api/v1/dashboard/evaluation-jobs/{job_id}`, `GET /api/v1/dashboard/violations`, `GET /api/v1/ops/status` | Protected operator telemetry and minimized `<=160`-char findings feeds. |
| **Metrics** | `GET /metrics` | Bounded-cardinality Prometheus exposition on backend `:8000` (not proxied through dashboard Nginx `:8080`). |

*When running locally with `api` port `8000` published, FastAPI's interactive OpenAPI documentation is available at `http://127.0.0.1:8000/docs`. In hardened deployments, all `/api/v1/*` operational endpoints require authenticated cookies and trusted `Origin`/`Referer` + `X-CSRF-Token` headers on state-changing requests.*

### Concise Async Evaluation Flow Example

```bash
# 1. Authenticate and save cookies (captures HttpOnly voxguard_session + voxguard_csrf)
curl -c cookies.txt -X POST http://127.0.0.1:8080/api/v1/dashboard/auth/login \
  -H "Content-Type: application/json" \
  -H "Origin: http://127.0.0.1:8080" \
  -d '{"username":"operator","password":"<your-operator-password>"}'

CSRF_TOKEN=$(awk '$6=="voxguard_csrf"{print $7}' cookies.txt)

# 2. Ingest a synthetic structured call
CALL_JSON=$(curl -sS -b cookies.txt -X POST http://127.0.0.1:8080/api/v1/calls \
  -H "Content-Type: application/json" \
  -H "Origin: http://127.0.0.1:8080" \
  -H "X-CSRF-Token: ${CSRF_TOKEN}" \
  -d '{
    "external_call_id": "demo-async-pitch-001",
    "started_at": "2026-12-03T12:00:00Z",
    "turns": [
      {"sequence_number": 1, "speaker": "customer", "content": "Am I approved already?", "timestamp": "2026-12-03T12:00:01Z"},
      {"sequence_number": 2, "speaker": "agent", "content": "Consider your credit approval a done deal.", "timestamp": "2026-12-03T12:00:03Z"}
    ]
  }')
CALL_ID=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["call"]["id"])' <<< "$CALL_JSON")

# 3. Queue an async combined evaluation job and inspect status
JOB_JSON=$(curl -sS -b cookies.txt -X POST "http://127.0.0.1:8080/api/v1/calls/${CALL_ID}/evaluation-jobs" \
  -H "Content-Type: application/json" \
  -H "Origin: http://127.0.0.1:8080" \
  -H "X-CSRF-Token: ${CSRF_TOKEN}" \
  -d '{"mode": "combined"}')
JOB_ID=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<< "$JOB_JSON")

curl -sS -b cookies.txt "http://127.0.0.1:8080/api/v1/evaluation-jobs/${JOB_ID}"
```

---

## Limitations and Future Work

Everything above describes verified current functionality. The capabilities below are **not yet implemented** and are prioritized by production readiness impact:

1. **High Priority — Access Control, Tenant Isolation & Secrets Management:**
   - Replace single-operator HMAC cookie authentication with **enterprise OIDC/SSO and RBAC** (`viewer`, `reviewer`, `admin` roles).
   - Add **multi-tenant data isolation**, centralized KMS/vault secret injection, and automated data retention/PII redaction schedules.
2. **High Priority — Production Scale & Worker Resilience:**
   - **Kubernetes / distributed cloud deployment** manifests with **horizontal Celery worker autoscaling** driven by queue depth and LLM RPM/TPM budgets.
   - **Production-scale load & soak testing** across realistic multi-hour audio bursts to validate sustained `100,000 calls/day` operation.
3. **Medium Priority — Evaluation Precision, Audio Fidelity & Provider Abstraction:**
   - **Pluggable, provider-independent LLM evaluation backends** beyond Groq with circuit-breaking fallback routing.
   - **Calibrated confidence scoring**, richer **speaker diarization** (`agent` vs. `customer` attribution in noisy audio), and broader multilingual/accent coverage.
4. **Product & Governance Extensions:**
   - Dynamic **policy authoring, canary rollout, and rollback workflows** in the dashboard.
   - **Human-in-the-loop review** annotations (false-positive / confirmed triage feedback loops), **webhook/Slack/PagerDuty alerting**, and long-term **compliance trend analytics**.

---

## Project Structure

```text
yubi-voxguard/
├── src/voxguard/
│   ├── api/            # FastAPI routes, cookie/CSRF auth, dependencies, correlation middleware
│   ├── audio/          # Upload format sniffing, ephemeral temp dirs, FFmpeg inspection
│   ├── core/           # Pydantic Settings, production startup guards, logging, metrics
│   ├── db/             # SQLAlchemy models, ORM mappers, engine & session lifecycle
│   ├── domain/         # Pure domain models, enums, ReDoS checks, violation fingerprinting
│   ├── llm/            # Groq Judge client, untrusted-data prompt builder, offset validator
│   ├── policy/         # Policy registry, default_pack.json, 5 rule types, evaluation metrics
│   ├── repositories/   # PostgreSQL/SQLite persistence + FOR UPDATE SKIP LOCKED outbox queries
│   ├── schemas/        # Pydantic v2 API request/response schemas
│   ├── services/       # Ingestion, audio STT, deterministic+hybrid evaluation, job & dashboard services
│   ├── transcription/  # Groq Whisper STT provider & response validation
│   └── workers/        # Celery app, prefork pool resource isolation, outbox Beat dispatcher, Redis health
├── frontend/           # React 19 + TypeScript + Vite 6 dashboard + Nginx reverse proxy
├── alembic/            # Database schema migrations (0001 through 0005)
├── tests/              # Unit, adversarial A–F, resilience, E2E, PG/Redis, & semantic benchmark suites
├── scripts/            # Reproducible ingestion, STT, eval, semantic, dashboard, & async benchmarks
├── docs/               # Architecture deep dive, 5-minute demo script, and verified UI screenshots
├── docker-compose.yml  # Hardened 7-container local stack (prod TLS & dev loopback overlays alongside)
└── SUBMISSION.md       # Challenge technical submission & AI assistance disclosure
```

---

## Documentation and Links

- **Architecture Deep Dive:** [docs/architecture.md](docs/architecture.md) — Transactional outbox state machine, worker isolation, reliability guarantees, and capacity analysis.
- **Interactive Demo Script:** [docs/demo-script.md](docs/demo-script.md) — Step-by-step ~5-minute live evaluation walkthrough.
- **Technical Submission & AI Assistance Disclosure:** [SUBMISSION.md](SUBMISSION.md) — Complete challenge summary and disclosed iterative AI coding assistance log.
- **Interactive API Reference (local backend):** `http://127.0.0.1:8000/docs` when running the Compose API service locally.
- **License:** [Apache License 2.0](LICENSE)

---

*Built for the Yubi Engineering Campus Challenge — Problem Statement 4.*
