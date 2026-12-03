# VoxGuard

**Yubi Engineering Campus Challenge — Problem Statement 4: AI Voice Agent Safety & Invariant Verification**

VoxGuard is a production-oriented validation framework designed to continuously audit autonomous voice agents operating at a target scale of 100,000 daily calls, detecting policy violations and safety breaches.

> **Current Phase:** **Phase 2 (Voice Conversation Processing)** — Adds secure multipart audio ingestion (`POST /api/v1/calls/{call_id}/audio`), magic-byte and stream validation, FFmpeg-backed normalization, Groq Whisper speech-to-text integration (`whisper-large-v3-turbo`), normalized timestamped segment-to-turn mapping, idempotent repeated-audio handling, and a reproducible transcription benchmark. Deterministic policy rules, LLM safety evaluation, Redis queues, and dashboards remain deferred to later phases.

---

## Technology Stack

- **Runtime:** Python 3.11+ (verified on Python 3.13.14)
- **Dependency Management:** `uv` (`pyproject.toml` + `uv.lock`)
- **API Framework:** FastAPI + Uvicorn + `python-multipart`
- **Validation & Settings:** Pydantic v2 + Pydantic Settings + `python-dotenv`
- **Persistence & Migrations:** SQLAlchemy 2.x + Alembic (SQLite locally, PostgreSQL-compatible)
- **Audio Processing:** Native PCM WAV inspection + FFmpeg/FFprobe (`FFmpegAudioProcessor`)
- **STT & LLM Client:** `groq` (`whisper-large-v3-turbo` STT, `openai/gpt-oss-120b` LLM)
- **Quality & Testing:** `pytest`, `httpx`, `ruff`, `mypy`
- **Packaging & CI:** Docker (non-root `python:3.13-slim` with `ffmpeg`), GitHub Actions

---

## Configuration

Copy `.env.example` to `.env` (never commit `.env`):

```bash
cp .env.example .env
```

Key Phase 2 environment variables (all with safe defaults):

| Variable | Default | Purpose |
|---|---|---|
| `GROQ_API_KEY` | *(empty)* | Groq API key (optional for `/health` and mocked tests; required for live STT) |
| `GROQ_STT_MODEL` | `whisper-large-v3-turbo` | Groq Whisper STT model ID |
| `GROQ_LLM_MODEL` | `openai/gpt-oss-120b` | Configured LLM model ID for future evaluation phases |
| `AUDIO_MAX_FILE_SIZE_MB` | `25` | Maximum audio upload size in MiB |
| `AUDIO_MAX_DURATION_SECONDS` | `1800` | Maximum allowed audio recording duration (seconds) |
| `AUDIO_TEMP_DIRECTORY` | *(system temp)* | Base directory for isolated per-request temporary audio files |
| `TRANSCRIPTION_TIMEOUT_SECONDS` | `60.0` | Timeout per Groq STT API request |

---

## Installation & Migrations

```bash
uv sync --locked
uv run alembic upgrade head
```

Start the API server:

```bash
uv run uvicorn voxguard.main:app --host 0.0.0.0 --port 8000 --reload
```

---

## Audio Ingestion Workflow & API Contract

### 1. Register an Audio Call (`POST /api/v1/calls` with `source="audio"`)

```json
{
  "external_call_id": "audio-call-2026-0001",
  "started_at": "2026-12-03T12:00:00Z",
  "source": "audio",
  "metadata": { "channel": "sip" }
}
```

### 2. Upload & Transcribe Audio (`POST /api/v1/calls/{call_id}/audio`)

Multipart form fields:
- `file`: Audio file (`wav`, `mp3`, `m4a`, `ogg`, `flac`, `webm`)
- `language` *(optional)*: ISO-639-1 hint (e.g. `en`)

Example:

```bash
curl -X POST "http://127.0.0.1:8000/api/v1/calls/<call_id>/audio" \
  -F "file=@recording.wav;type=audio/wav" \
  -F "language=en"
```

### Supported Audio Formats

- **WAV (`.wav`)**: Validated natively via `wave` + `RIFF...WAVE` magic bytes (works even without `ffmpeg` on PATH); normalized to 16 kHz mono PCM WAV when `ffmpeg` is available.
- **MP3 (`.mp3`), M4A (`.m4a`), OGG (`.ogg`), FLAC (`.flac`), WEBM (`.webm`)**: Validated via magic bytes and probed/normalized with `ffprobe`/`ffmpeg` when installed on the host or inside the Docker image.

### Error Responses

| Status | Meaning |
|---|---|
| `404` | `call_id` does not exist |
| `409` | Call already has a text conversation or a different audio transcription (never silently overwritten) |
| `413` | Upload exceeds `AUDIO_MAX_FILE_SIZE_MB` |
| `415` | Unsupported file extension, MIME type, or missing FFmpeg codecs |
| `422` | Empty file, path-traversal filename, spoofed/corrupt audio, excessive duration, or no speech detected |
| `429` | Groq STT rate limit exhausted after retries |
| `502` | Groq authentication failure or malformed STT response |
| `503` | `GROQ_API_KEY` not configured or upstream STT unavailable |
| `504` | Groq STT request timed out |

*(Identical repeated audio uploads for the same call return `200 OK` with `idempotent_replay: true` without re-calling Groq.)*

### Privacy, Data Retention & Transcription Limitations

- **No permanent raw audio retention:** Uploads stream into an isolated per-request temporary directory using server-generated UUID filenames (`uuid4().hex`) and are deleted immediately in `finally` regardless of success or error.
- **No secret or transcript logging:** Structured JSON logs record `correlation_id`, `call_id`, `audio_sha256`, duration, and timing metrics—never API keys or raw transcript text.
- **Speaker attribution:** Groq Whisper does not currently provide speaker diarization; undiarized segments are explicitly stored as `speaker="unknown"` rather than guessing `agent` vs `customer`. `speaker_label` is preserved on `conversation_turns` to support future diarization models.

---

## Testing, Benchmark & Code Quality

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy src scripts alembic
uv run python scripts/benchmark_transcription.py
```

Pass `--live` to `scripts/benchmark_transcription.py` when `GROQ_API_KEY` is configured to measure a separate real Groq Whisper STT probe alongside local processing latency.

---

## Docker

```bash
docker build -t voxguard:phase2 .
docker run --rm -p 8000:8000 voxguard:phase2
```

The Docker image bundles `ffmpeg`, runs as non-root user `voxguard`, includes Alembic migrations, and passes `/health` without requiring `GROQ_API_KEY`.

---

## Project Structure

```text
yubi-voxguard/
├── .dockerignore
├── .env.example
├── .github/workflows/ci.yml
├── .gitignore
├── .python-version
├── Dockerfile
├── LICENSE
├── Makefile
├── README.md
├── SUBMISSION.md
├── alembic.ini
├── pyproject.toml
├── uv.lock
├── alembic/
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
│       ├── 0001_initial_phase1_schema.py
│       └── 0002_phase2_transcription_tables.py
├── docs/architecture.md
├── scripts/
│   ├── benchmark_ingestion.py
│   ├── benchmark_transcription.py
│   └── check_groq.py
├── src/voxguard/
│   ├── __init__.py
│   ├── main.py
│   ├── api/
│   │   ├── dependencies.py
│   │   ├── middleware.py
│   │   └── routes/{audit_jobs,calls,health}.py
│   ├── audio/
│   │   ├── __init__.py
│   │   ├── processor.py
│   │   └── storage.py
│   ├── core/
│   │   ├── config.py
│   │   ├── exceptions.py
│   │   └── logging.py
│   ├── db/
│   │   ├── base.py
│   │   ├── mappers.py
│   │   ├── models.py
│   │   └── session.py
│   ├── domain/
│   │   ├── enums.py
│   │   ├── models.py
│   │   └── transcription.py
│   ├── repositories/
│   │   ├── audit_job_repository.py
│   │   └── call_repository.py
│   ├── schemas/
│   │   ├── call.py
│   │   ├── common.py
│   │   └── transcription.py
│   ├── services/
│   │   ├── audio_transcription_service.py
│   │   └── ingestion_service.py
│   └── transcription/
│       ├── __init__.py
│       └── provider.py
└── tests/
    ├── conftest.py
    ├── test_audio_ingestion_api.py
    ├── test_audio_processor.py
    ├── test_config.py
    ├── test_domain.py
    ├── test_health.py
    ├── test_ingestion_api.py
    ├── test_repository_db.py
    └── test_transcription_provider.py
```
