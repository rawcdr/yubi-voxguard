FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Install FFmpeg for audio format probing and normalization
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg && \
    rm -rf /var/lib/apt/lists/*

# Install runtime dependencies first for better layer caching
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project

# Copy application source and package metadata, then install non-editably
COPY README.md alembic.ini ./
COPY alembic ./alembic
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# Create non-root runtime user
RUN groupadd --system voxguard && \
    useradd --system --gid voxguard --create-home voxguard && \
    chown -R voxguard:voxguard /app

USER voxguard

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]

CMD ["uvicorn", "voxguard.main:app", "--host", "0.0.0.0", "--port", "8000"]
