"""Shared pytest fixtures for database-backed Phase 1 tests."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from voxguard.core.config import Settings
from voxguard.db import Base, create_db_engine
from voxguard.main import create_app


@pytest.fixture()
def db_engine(tmp_path: Path) -> Iterator[Engine]:
    """Create an isolated file-backed SQLite engine with Phase 1 schema."""
    db_file = tmp_path / "test_voxguard.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture()
def test_app(db_engine: Engine) -> FastAPI:
    """Create a FastAPI app wired to the isolated test SQLite engine."""
    settings = Settings(
        _env_file=None,
        app_env="test",
        debug=False,
        groq_api_key=None,
        dashboard_auth_required=False,
        dashboard_admin_password=None,
        dashboard_session_secret=None,
        log_level="INFO",
    )
    return create_app(settings=settings, engine=db_engine)


@pytest.fixture()
def client(test_app: FastAPI) -> Iterator[TestClient]:
    """Yield an HTTP TestClient against the test FastAPI application."""
    with TestClient(test_app) as test_client:
        yield test_client
