# VoxGuard Architecture (Phase 0 Foundation)

## Scope

Phase 0 establishes the production-oriented Python service skeleton, configuration validation, centralized logging, automated quality gates, and container packaging for **VoxGuard** (Problem Statement 4: AI Voice Agent Safety & Invariant Verification).

No AI safety evaluation logic, voice pipeline, or dashboard is implemented in Phase 0.

## Phase 0 Component Layout

```text
HTTP Client / Probe
        │
        ▼
  FastAPI App (voxguard.main:create_app)
   ├── Lifespan startup/shutdown logging
   ├── Global JSON exception handlers
   ├── Centralized logging + SensitiveDataFilter (voxguard.core.logging)
   ├── Typed settings loader + validator (voxguard.core.config)
   └── GET /health (voxguard.api.routes.health)
```

## Key Design Decisions

1. **Application Factory (`create_app`)**: Accepts an optional `Settings` instance and overrides `get_settings` via FastAPI dependency overrides so tests remain isolated without mutating global environment state.
2. **Secret-Safe Configuration & Logging**:
   - `GROQ_API_KEY` uses `pydantic.SecretStr | None` and normalizes blank strings to `None`, allowing service startup and `/health` verification without external credentials.
   - `SensitiveDataFilter` redacts both configured secret values and Groq key patterns (`gsk_...`) from log messages and format arguments.
3. **Reproducible Environment (`uv` + `uv.lock`)**: All direct runtime and development dependencies are pinned with compatible version bounds in `pyproject.toml` and resolved deterministically in `uv.lock`.
4. **Non-Root Container Packaging**: `Dockerfile` installs runtime dependencies into `/app/.venv` via `uv sync --locked --no-dev`, switches to the unprivileged `voxguard` user, and probes `/health` using Python's standard library.

## Planned Evolution (Future Phases — Not Yet Implemented)

- **Phase 1+**: Audio ingestion / STT integration, deterministic invariant rule engine, LLM-based safety evaluator, persistent audit store, queue workers for 100k calls/day target throughput, and operator dashboard.
