# VoxGuard

**Yubi Engineering Campus Challenge — Problem Statement 4: AI Voice Agent Safety & Invariant Verification**

VoxGuard is a production-oriented validation framework designed to continuously audit autonomous voice agents operating at a target scale of 100,000 daily calls, detecting policy violations and safety breaches.

> **Current Phase:** **Phase 0 (Foundation Only)** — Establishes project structure, reproducible `uv` dependency management, Pydantic configuration, centralized secret-safe logging, FastAPI `/health` endpoint, automated tests, linting/typechecking, CI, and container packaging. AI safety engines, voice pipelines, and dashboards are intentionally deferred to later phases.

---

## Problem Statement

Autonomous voice agents in high-volume production environments must strictly uphold regulatory, conversational, and operational invariants. VoxGuard provides the auditing backbone to verify safety compliance across transcripts and agent actions before violations impact customers.

---

## Technology Stack

- **Runtime:** Python 3.11+ (tested on Python 3.13)
- **Dependency Management:** `uv` (`pyproject.toml` + `uv.lock`)
- **API Framework:** FastAPI + Uvicorn
- **Configuration:** Pydantic v2 + Pydantic Settings + `python-dotenv`
- **LLM / STT Client (Phase 1+):** `groq`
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

   `GROQ_API_KEY` may remain empty during Phase 0; the application starts and serves `/health` without external credentials.

---

## Installation

Install the isolated virtual environment and locked dependencies:

```bash
uv sync --locked
```

Or using Make (Linux/macOS/WSL/Git Bash with `make`):

```bash
make install
```

---

## Running the Application

Start the FastAPI development server:

```bash
uv run uvicorn voxguard.main:app --host 0.0.0.0 --port 8000 --reload
```

Or with Make:

```bash
make run
```

Verify the health endpoint:

```bash
curl http://127.0.0.1:8000/health
```

Expected response:

```json
{
  "status": "ok",
  "app": "VoxGuard",
  "version": "0.1.0",
  "environment": "development"
}
```

### Optional Groq Connectivity Check

If `GROQ_API_KEY` is configured in `.env` or the shell environment:

```bash
uv run python scripts/check_groq.py
```

If `GROQ_API_KEY` is unset, the script reports that connectivity testing was skipped and exits cleanly.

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
uv run mypy src
```

Or with Make:

```bash
make test
make lint
make format
make typecheck
make check
```

---

## Docker

Build and run the container locally:

```bash
docker build -t voxguard:phase0 .
docker run --rm -p 8000:8000 voxguard:phase0
```

The container runs as a non-root user (`voxguard`), exposes port `8000`, includes a `HEALTHCHECK` against `/health`, and starts without requiring `GROQ_API_KEY`.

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
├── Makefile
├── README.md
├── SUBMISSION.md
├── pyproject.toml
├── uv.lock
├── docs/
│   └── architecture.md
├── scripts/
│   └── check_groq.py
├── src/
│   └── voxguard/
│       ├── __init__.py
│       ├── main.py
│       ├── api/
│       │   ├── __init__.py
│       │   └── routes/
│       │       ├── __init__.py
│       │       └── health.py
│       └── core/
│           ├── __init__.py
│           ├── config.py
│           └── logging.py
└── tests/
    ├── __init__.py
    ├── test_config.py
    └── test_health.py
```
