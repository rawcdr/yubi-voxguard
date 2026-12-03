# VoxGuard

**Yubi Engineering Campus Challenge — Problem Statement 4: AI Voice Agent Safety & Invariant Verification**

VoxGuard is a production-oriented validation framework designed to continuously audit autonomous voice agents operating at a target scale of 100,000 daily calls, detecting policy violations and safety breaches.

> **Current Phase:** **Phase 4 (LLM-as-a-Judge Semantic Evaluation)** — Adds a pluggable `LLMJudgeProvider` (`GroqLLMJudgeProvider` with `openai/gpt-oss-120b`), prompt-injection-resistant versioned prompts (`semantic-judge-v1.0`), strict Pydantic + exact character-offset validation, hybrid deterministic + semantic aggregation (`deterministic_only` vs `combined` modes) with overlap deduplication and fail-closed `PARTIAL` status, Alembic migration `0004`, a 16-sample semantic dataset, and hybrid precision/recall/F1 benchmarking. Redis/Celery queues, multi-worker pipelines, and UI dashboards remain deferred to later phases.

---

## Technology Stack

- **Runtime:** Python 3.11+ (verified on Python 3.13.14)
- **Dependency Management:** `uv` (`pyproject.toml` + `uv.lock`)
- **API Framework:** FastAPI + Uvicorn + `python-multipart`
- **Validation & Settings:** Pydantic v2 + Pydantic Settings + `python-dotenv`
- **Persistence & Migrations:** SQLAlchemy 2.x + Alembic (`0001`–`0004`, SQLite locally, PostgreSQL-compatible)
- **Audio Processing:** Native PCM WAV inspection + FFmpeg/FFprobe (`FFmpegAudioProcessor`)
- **Policy & Semantic Engine:** Configurable JSON policy pack (`default_pack.json`) + ReDoS-guarded deterministic rule engine + Groq LLM-as-a-Judge (`phase4-hybrid-v1`)
- **STT & LLM Client:** `groq` (`whisper-large-v3-turbo` STT, `openai/gpt-oss-120b` LLM)
- **Quality & Testing:** `pytest`, `httpx`, `ruff`, `mypy`
- **Packaging & CI:** Docker (non-root `python:3.13-slim` with `ffmpeg`), GitHub Actions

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
- **Next Scale Step (Deferred):** Running LLM-as-a-Judge across 100,000 daily calls synchronously in web workers is impractical; Phase 5 will introduce asynchronous Redis/worker queues and selective routing.

---

## Phase 2 Audio Ingestion Workflow & API Contract

- **Register call:** `POST /api/v1/calls` with `"source": "audio"` (for audio-first calls without pre-existing turns).
- **Upload & transcribe:** `POST /api/v1/calls/{call_id}/audio` (`wav`, `mp3`, `m4a`, `ogg`, `flac`, `webm`).
- **Relative vs. Absolute Timestamps:** `start_seconds`/`end_seconds` are relative offsets from `0.0`s (validated against recording duration); `turns[*].timestamp` is absolute UTC (`call.started_at + timedelta(seconds=start_seconds)`).
- **Privacy & Retention:** Raw audio exists only in an isolated per-request temporary directory using server UUID filenames and is deleted immediately in `finally`. Logs never record API keys or transcript text.

---

## Testing, Benchmarks & Code Quality

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy src scripts alembic
uv run python scripts/benchmark_evaluation.py
uv run python scripts/benchmark_semantic.py
uv run python scripts/benchmark_semantic.py --live
uv run python scripts/benchmark_transcription.py
```

---

## Docker

```bash
docker build -t voxguard:phase4 .
docker run --rm -p 8000:8000 voxguard:phase4
```
