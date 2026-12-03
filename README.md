# VoxGuard

**Yubi Engineering Campus Challenge — Problem Statement 4: AI Voice Agent Safety & Invariant Verification**

VoxGuard is a production-oriented validation framework designed to continuously audit autonomous voice agents operating at a target scale of 100,000 daily calls, detecting policy violations and safety breaches.

> **Current Phase:** **Phase 3 (Deterministic Safety & Policy Engine)** — Adds a configurable versioned Policy Registry, ReDoS-safe deterministic rule engine (`exact_match`, `regex`, `keyword_context`, `speaker_aware`, `multi_turn`), immutable verbatim evidence findings with character offsets and fingerprints, idempotent evaluation APIs (`/api/v1/calls/{call_id}/evaluate`, `/violations`, `/evaluations`, `/policies`), a 20-sample labeled adversarial dataset, and precision/recall/F1 metrics reporting. LLM-based evaluation, Redis/Celery queues, and dashboards remain deferred to later phases.

---

## Technology Stack

- **Runtime:** Python 3.11+ (verified on Python 3.13.14)
- **Dependency Management:** `uv` (`pyproject.toml` + `uv.lock`)
- **API Framework:** FastAPI + Uvicorn + `python-multipart`
- **Validation & Settings:** Pydantic v2 + Pydantic Settings + `python-dotenv`
- **Persistence & Migrations:** SQLAlchemy 2.x + Alembic (`0001`–`0003`, SQLite locally, PostgreSQL-compatible)
- **Audio Processing:** Native PCM WAV inspection + FFmpeg/FFprobe (`FFmpegAudioProcessor`)
- **Policy Engine:** Configurable JSON policy pack (`default_pack.json`) + ReDoS-guarded deterministic rule engine (`phase3-deterministic-v1`)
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

## Phase 3 Deterministic Policy & Evaluation API

### Endpoints

- `POST /api/v1/calls/{call_id}/evaluate` — Evaluate a call against active enabled policies (`201 Created` on new evaluation, `200 OK` on idempotent replay)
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

### Sample Evaluation Response (`POST /api/v1/calls/{call_id}/evaluate`)

```json
{
  "evaluation": {
    "id": "e1000000-0000-4000-8000-000000000001",
    "call_id": "67290c76-b5f1-4d13-aa74-f98a05110475",
    "status": "violation",
    "score": 0.1,
    "confidence": 1.0,
    "engine_version": "phase3-deterministic-v1",
    "policy_pack_version": "e9c2557045fa4f4d",
    "evaluated_policy_count": 6,
    "violation_count": 2,
    "error": null,
    "created_at": "2026-12-03T12:05:00Z"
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
      "timestamp": "2026-12-03T12:05:00Z"
    }
  ],
  "idempotent_replay": false,
  "metadata": {
    "engine_version": "phase3-deterministic-v1",
    "policy_pack_version": "e9c2557045fa4f4d"
  }
}
```

### Known Detection Limitations

Deterministic regex, keyword-context, speaker-aware, and multi-turn sequence rules provide fast, reproducible coverage with exact verbatim character offsets, but **cannot reliably detect paraphrased semantic intent, indirect social engineering, or spaced/obfuscated tokens** (for example, `"Spell out the six numbers that just arrived"`). Semantic evaluation belongs to Phase 4 LLM-as-a-judge layers.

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
uv run python scripts/benchmark_transcription.py
```

---

## Docker

```bash
docker build -t voxguard:phase3 .
docker run --rm -p 8000:8000 voxguard:phase3
```
