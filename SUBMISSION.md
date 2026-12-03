# Yubi Engineering Campus Challenge — Technical Submission

> **Repository:** <https://github.com/rawcdr/yubi-voxguard> (`main`)  
> **Problem Statement:** Problem Statement 4 — AI Voice Agent Safety & Invariant Verification  
> **Status:** Complete (Phases 0–7 Verified)

## 1. Problem Motivation & Objectives

Autonomous financial voice agents operating at high call volumes introduce operational, compliance, and security risks: requesting OTPs/PINs, leaking card or tax identifiers, promising guaranteed credit approvals, fabricating settlement statuses, or obeying user prompt injections. Manually sampling recordings misses rare failures. **VoxGuard** provides a reproducible validation framework combining fast deterministic rules, grounded semantic LLM judging, durable asynchronous execution, and operator audit visibility.

## 2. Architecture Overview

VoxGuard cleanly separates API routing, domain invariants, schema validation, repository persistence, evaluation/job services, Celery workers, and the React operations frontend:

- **Ingestion & Audio Pipeline:** Idempotent `POST /api/v1/calls` and multipart `POST /api/v1/calls/{id}/audio` endpoints validate formats via magic-byte sniffing, normalize recordings with FFmpeg inside temporary request-scoped directories deleted in `finally`, transcribe via Groq Whisper (`whisper-large-v3-turbo`), and persist UTC-aligned turns (`0001`–`0005` Alembic migrations).
- **Deterministic Engine (`sub-5ms`):** ReDoS-validated regex, speaker-aware patterns, keyword exclusions, and multi-turn conversation rules evaluate `default_pack.json` (**demonstration rulesets only**, never proprietary Yubi policies). Every violation binds exact turn character offsets (`turn.content[char_start:char_end] == evidence`).
- **LLM Semantic Judge:** Optional `combined` mode runs `GroqLLMJudgeProvider` (`openai/gpt-oss-120b`) with transcripts isolated JSON-encoded inside `<UNTRUSTED_TRANSCRIPT>` delimiters. Findings undergo strict Pydantic validation (`extra="forbid"`), registered policy/severity checks, and exact offset matching. Deterministic findings cannot be erased or downgraded; semantic outages fail closed as `partial` (`score=0.0`), never `passed`.
- **Async Outbox & Workers:** `POST /evaluation-jobs` atomically writes `EvaluationJob` and `OutboxEvent` rows in PostgreSQL 16 before publishing `{job_id, correlation_id}` over Redis 7 to JSON-only Celery workers. Atomic DB leases enforce **at-least-once delivery with idempotent execution**, outbox exhaustion marks jobs `failed` (`outbox_exhausted`) for safe replay, and Beat sweeps recover expired crashed worker leases. Celery children isolate DB/Redis pools per prefork process.
- **Operations Dashboard (`:8080`):** Containerized React 19 / TypeScript / Vite 6 SPA proxied by Nginx (`docker-compose.yml`), surfacing 6 views (`Overview`, `Evaluation Jobs`, `Job Detail`, `Violations`, `Workers & Infra`, `Policies`) with `<=160`-char minimized evidence snippets and zero raw transcripts. Protected operational endpoints enforce HMAC-SHA256 `HttpOnly; SameSite=Strict` cookies, server-side logout token revocation, login brute-force lockout (`429`), Origin/Referer + `X-CSRF-Token` validation, secret rotation support, and fail-fast `APP_ENV=production` startup checks. *(Single-operator demo auth only; enterprise deployments require OIDC/SSO + TLS with `DASHBOARD_COOKIE_SECURE=true`.)*

## 3. Verification, Benchmarks & Limitations

- **Test Coverage:** `147 passed, 3 skipped` in default deterministic CI (`ruff`, `mypy`, Vite/Vitest `5 passed` + secret scan); live PostgreSQL 16 + Redis 7 integration (`2 passed`) and live Groq E2E probe verified separately with explicit environment flags. Covers audio validation, adversarial categories A–F (sensitive info, commitments, claims, prompt injections, evidence integrity, state invariants), and DB/Redis/worker crash recovery.
- **Measured Local Benchmarks (`Windows 11`, `12` CPUs):**
  - Call Ingestion (SQLite HTTP): `110.1 calls/sec` (`p50=8.69ms`, `p99=20.82ms`).
  - Deterministic Engine (SQLite): `203.2 evals/sec` (`mean=4.92ms`, `p99=6.24ms`); 20-call adversarial baseline: `Precision=1.0000`, `Recall=0.8571`, `F1=0.9231` (explicit deterministic gaps on paraphrased prompts recovered by combined semantic layer in 16-sample mock benchmark: `F1=1.0000` — **not** production validation).
  - Live Groq Single Probe (`openai/gpt-oss-120b`): `2649.33ms`.
  - Dashboard API (SQLite, 40 reqs/route): `overview` `p50=10.971ms` / `p99=18.76ms`; `0` errors.
  - Docker Compose Async (`60` calls, `8` concurrent clients, `4` worker processes): `60/60` completed (`0%` failure), `8.71 jobs/sec`, `e2e p50=36.84ms` / `p99=433.98ms`.
- **100k Calls/Day Target Math:** `100,000 calls/day` equals `1.157 calls/sec` average (`~5.79 calls/sec` at `5x` burst). At `~2.3s` per LLM judge request, mathematical concurrency reaches `>=14` active LLM requests before retry overhead, Groq RPM/TPM quotas, queue headroom, multi-node PostgreSQL sizing, and alerting. Current single-host Compose benchmarks do **not** prove `100,000`-call/day production capacity.

## 4. Tech Stack & Quick Start

Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PostgreSQL 16, Redis 7, Celery 5, Groq SDK, FFmpeg, React 19, TypeScript, Vite 6, Nginx, Docker Compose, `uv`, `pytest`, `vitest`, `ruff`, `mypy`.

Run locally from a fresh clone:

```powershell
Copy-Item .env.example .env  # set DB/Redis/Dashboard secrets & optional GROQ_API_KEY
docker compose up -d --build --wait
# Open http://127.0.0.1:8080 | Demo guide: docs/demo-script.md
```

## 5. AI Assistance Disclosure & Audit Log

AI coding assistance was used iteratively across Phases 0–7 for architectural scaffolding, boilerplate, test expansion, and documentation drafting. Every requirement, security invariant, schema contract, and benchmark result was independently verified by running `ruff`, `mypy`, `pytest`, `vitest`, headless browser checks, clean-DB migrations, and live Docker Compose stacks on the committed code.
