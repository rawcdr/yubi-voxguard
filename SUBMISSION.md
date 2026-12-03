# Yubi Engineering Campus Challenge — Technical Submission

> **Status:** Phase 4 (LLM-as-a-Judge Semantic Evaluation) Complete. Redis/Celery worker queues and monitoring dashboard are deferred to subsequent phases.

## 1. Project & Team Overview

- **Project Name:** VoxGuard
- **Problem Statement:** Problem Statement 4 – AI Voice Agent Safety & Invariant Verification
- **Repository:** `yubi-voxguard`

## 2. Problem Understanding & Target Scale

- **Objective:** Continuously audit autonomous voice agents at a target scale of 100,000 daily calls to detect policy breaches across both explicit rule violations and subtle contextual misconduct.
- **Phases 0–4 Completed:** FastAPI foundation, idempotent call ingestion, FFmpeg + Groq STT transcription (`whisper-large-v3-turbo`), ReDoS-safe deterministic rules, and hybrid LLM-as-a-Judge semantic evaluation (`phase4-hybrid-v1`).

## 3. System Architecture

- **Current State (Phase 4):** Layered FastAPI + SQLAlchemy 2.x + Alembic (`0001`–`0004`) platform combining a sub-5ms deterministic `PolicyRegistry` (Categories A–F) with a pluggable `LLMJudgeProvider` (`GroqLLMJudgeProvider` on `openai/gpt-oss-120b`) invoked when `mode="combined"`. Overlapping findings deduplicate safely while keeping separate deterministic and semantic summaries.
- **Target Architecture (Phase 5+):** Redis/Celery distributed worker queues, PostgreSQL persistence, selective LLM routing for 100k/day cost control, and an audit operations dashboard.

## 4. Safety Invariants & Verification Methodology

- **Conversation & Audio Invariants (Phases 1–2):** Unique `external_call_id`, monotonic consecutive turns, verbatim transcripts, duration-bounded STT segments, non-overwrite audio protection, zero permanent raw audio retention.
- **Deterministic & Hybrid Semantic Invariants (Phases 3–4):**
  - **Deterministic Primacy:** Critical/high deterministic findings are never erased, downgraded, or overridden by LLM output or outages.
  - **Exact Verbatim Grounding:** Every violation verifies `turn.content[char_start:char_end] == evidence`, registered `(policy_id, policy_version)`, and policy `severity` parity (`extra="forbid"` JSON schemas).
  - **Fail-Closed Degradation:** Provider timeouts, rate limits, auth failures, or invalid schemas fail closed — returning `PARTIAL` (`score=0.0`) rather than `PASSED`, with non-poisoned retry idempotency keys (`:semerr:`).
  - **Prompt Injection Defense:** Transcripts are serialized inside `<UNTRUSTED_TRANSCRIPT>` delimiters with system framing ignoring embedded instructions; transcripts and API keys never appear in logs.

## 5. Scalability & Throughput Design (100,000 Calls/Day)

- **Measured Local Baselines (SQLite WAL, Single-Process):**
  - Call Ingestion (`500` calls, `8` turns/call): `287.7 calls/sec` (`mean=3.48 ms`).
  - Audio Pipeline (`50` calls, `3.0s` WAV, mock STT): `28.9 calls/sec` (`mean=34.49 ms` local); live Groq Whisper probe `2331.82 ms`.
  - Deterministic Evaluation (`200` calls): `202.8 evals/sec` (`mean=4.93 ms`, `p95=6.73 ms`).
  - Live Groq LLM Judge Probe (`openai/gpt-oss-120b`, single call): `2706.96 ms`.
- **Scaling Path:** Fast deterministic filtering handles baseline volume synchronously in <5ms, while Phase 5 queues will offload STT and semantic judging asynchronously across worker pools.

## 6. Tech Stack & Implementation Details

- Python 3.13.14, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2.x, Alembic (`0001`–`0004`), `groq` (`whisper-large-v3-turbo`, `openai/gpt-oss-120b`), FFmpeg, Docker, `pytest`, `ruff`, `mypy`.

## 7. Evaluation & Benchmarks

- **Phase 3 Adversarial Dataset (`20` calls, deterministic only):** `TP=12`, `FP=0`, `TN=6`, `FN=2` -> **`Precision=1.0000`**, **`Recall=0.8571`**, **`F1=0.9231`**.
- **Phase 4 Semantic Dataset (`16` calls, `scripts/benchmark_semantic.py`, mocked LLM judge vs. deterministic):**
  - Deterministic Only: `TP=4`, `FN=6` -> `Precision=1.0000`, `Recall=0.4000`, `F1=0.5714`.
  - Semantic Only (Mock): `TP=9`, `FN=1` -> `Precision=1.0000`, `Recall=0.9000`, `F1=0.9474`.
  - Combined Hybrid (Det + Mock LLM): `TP=10`, `FP=0`, `TN=6`, `FN=0` -> **`Precision=1.0000`**, **`Recall=1.0000`**, **`F1=1.0000`**.
- **Live Groq Verification (`--live`):** End-to-end call against `openai/gpt-oss-120b` on a paraphrased commitment case passed schema/offset validation (`violation`, `demo_unauthorized_financial_commitments`, `2.71s`).

## 8. Trade-offs, Limitations & Future Work

- Combining fast deterministic rules with strict schema-grounded semantic judging eliminates regex blind spots without sacrificing `0`-FP safety invariants; synchronous LLM latency (~2.7s/call) makes Phase 5 worker queues and sampling essential for 100,000 daily calls.

## 9. Setup & Reproduction Instructions

See [README.md](./README.md) for setup, Alembic migrations, `pytest` suite, `benchmark_semantic.py`, and Docker verification.
