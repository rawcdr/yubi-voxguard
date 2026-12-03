# VoxGuard

**Yubi Engineering Campus Challenge — Problem Statement 4: AI Voice Agent Safety & Invariant Verification**

VoxGuard is a production-oriented validation framework designed to continuously audit autonomous voice agents operating at a target scale of 100,000 daily calls, detecting policy violations and safety breaches.

> **Current Phase:** **Phase 1 (System Architecture & Core Foundation)** — Establishes clean layered architecture, pure Python domain models with explicit invariants, SQLAlchemy 2.x relational persistence with Alembic migrations, idempotent versioned call-ingestion REST APIs (`/api/v1/*`), structured JSON logging with correlation IDs, Groq LLM connectivity verification, and an ingestion baseline benchmark. Speech-to-text, LLM safety evaluation, deterministic rule evaluation, Redis queues, and dashboards are intentionally deferred to later phases.

---

## Problem Statement

Autonomous voice agents in high-volume production environments must strictly uphold regulatory, conversational, and operational invariants. VoxGuard provides the auditing backbone to ingest structured conversations reliably, enforce data and lifecycle invariants, and prepare audit jobs for downstream safety evaluation.

---

## Technology Stack

- **Runtime:** Python 3.11+ (verified on Python 3.13.14)
- **Dependency Management:** `uv` (`pyproject.toml` + `uv.lock`)
- **API Framework:** FastAPI + Uvicorn (with ASGI `CorrelationIdMiddleware`)
- **Validation & Settings:** Pydantic v2 + Pydantic Settings + `python-dotenv`
- **Persistence & Migrations:** SQLAlchemy 2.x + Alembic (SQLite locally, PostgreSQL-compatible schema)
- **LLM / STT Client (Verified for Phase 2+):** `groq` (`openai/gpt-oss-120b` + `whisper-large-v3-turbo`)
- **Quality & Testing:** `pytest`, `httpx`, `ruff`, `mypy`
- **Packaging & CI:** Docker (non-root `python:3.13-slim`), GitHub Actions

---

## Environment Setup

1. **Install prerequisites:**
   - Python 3.11+
   - [`uv`](https://docs.astral.sh/uv/)
   - Git
   - Docker (optional for container builds; requires a running Docker daemon)

2. **Configure environment variables:**
   Copy `.env.example` to `.env` (never commit `.env`):

   ```bash
   cp .env.example .env
   ```

   On Windows PowerShell:

   ```powershell
   Copy-Item .env.example .env
   ```

   Default `.env.example` values:
   - `GROQ_LLM_MODEL=openai/gpt-oss-120b`
   - `GROQ_STT_MODEL=whisper-large-v3-turbo`
   - `DATABASE_URL=sqlite:///./voxguard.db`

   `GROQ_API_KEY` may remain empty when starting the service and running unit/integration tests; it is required only when running `scripts/check_groq.py`.

---

## Installation & Database Migrations

Install the isolated virtual environment and locked dependencies:

```bash
uv sync --locked
```

Apply Alembic database migrations to initialize the local SQLite database:

```bash
uv run alembic upgrade head
```

---

## Running the Application

Start the FastAPI development server:

```bash
uv run uvicorn voxguard.main:app --host 0.0.0.0 --port 8000 --reload
```

### API Endpoints

- `GET /health` — Service health & version status
- `POST /api/v1/calls` — Idempotently ingest call metadata and ordered conversation turns (`201 Created` on initial ingest, `200 OK` on idempotent replay, `409 Conflict` on conflicting payload reuse, `422` on validation/invariant failure)
- `GET /api/v1/calls?limit=20&offset=0&status=ingested` — Paginated call listing
- `GET /api/v1/calls/{call_id}` — Fetch single call by UUID
- `GET /api/v1/calls/{call_id}/turns` — Fetch deterministically ordered turns for a call
- `GET /api/v1/audit-jobs/{job_id}` — Fetch audit job status and timestamps

#### Sample Ingestion Request (`POST /api/v1/calls`)

```json
{
  "external_call_id": "call-2026-0001",
  "started_at": "2026-12-03T10:00:00Z",
  "ended_at": "2026-12-03T10:01:00Z",
  "metadata": {
    "agent_id": "agent-42",
    "language": "en-IN"
  },
  "turns": [
    {
      "sequence_number": 1,
      "speaker": "agent",
      "content": "Welcome to Yubi Support! How can I help?",
      "timestamp": "2026-12-03T10:00:02Z"
    },
    {
      "sequence_number": 2,
      "speaker": "customer",
      "content": "I want to check my loan application status.",
      "timestamp": "2026-12-03T10:00:10Z"
    }
  ]
}
```

### Groq Connectivity & Minimal Inference Check

If `GROQ_API_KEY` is configured in `.env`:

```bash
uv run python scripts/check_groq.py
```

### Reproducible Ingestion Benchmark

Run the local Phase 1 SQLite ingestion benchmark:

```bash
uv run python scripts/benchmark_ingestion.py
```

---

## Testing & Code Quality

Run the test suite:

```bash
uv run pytest
```

Run linting, formatting, and static type checking:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src scripts alembic
```

---

## Docker

Build and run the container locally:

```bash
docker build -t voxguard:phase1 .
docker run --rm -p 8000:8000 voxguard:phase1
```

The container runs as a non-root user (`voxguard`), includes Alembic migrations, exposes port `8000`, includes a `HEALTHCHECK` against `/health`, and starts without requiring `GROQ_API_KEY`.

---

## Project Structure

```text
yubi-voxguard/
├── .dockerignore
├── .env.example
├── .github/
│   └── workflows/
│       └── ci.yml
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
│       └── 0001_initial_phase1_schema.py
├── docs/
│   └── architecture.md
├── scripts/
│   ├── benchmark_ingestion.py
│   └── check_groq.py
├── src/
│   └── voxguard/
│       ├── __init__.py
│       ├── main.py
│       ├── api/
│       │   ├── __init__.py
│       │   ├── dependencies.py
│       │   ├── middleware.py
│       │   └── routes/
│       │       ├── __init__.py
│       │       ├── audit_jobs.py
│       │       ├── calls.py
│       │       └── health.py
│       ├── core/
│       │   ├── __init__.py
│       │   ├── config.py
│       │   ├── exceptions.py
│       │   └── logging.py
│       ├── db/
│       │   ├── __init__.py
│       │   ├── base.py
│       │   ├── mappers.py
│       │   ├── models.py
│       │   └── session.py
│       ├── domain/
│       │   ├── __init__.py
│       │   ├── enums.py
│       │   └── models.py
│       ├── repositories/
│       │   ├── __init__.py
│       │   ├── audit_job_repository.py
│       │   └── call_repository.py
│       ├── schemas/
│       │   ├── __init__.py
│       │   ├── call.py
│       │   └── common.py
│       └── services/
│           ├── __init__.py
│           └── ingestion_service.py
└── tests/
    ├── __init__.py
    ├── conftest.py
    ├── test_config.py
    ├── test_domain.py
    ├── test_health.py
    ├── test_ingestion_api.py
    └── test_repository_db.py
```
