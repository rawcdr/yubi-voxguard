"""Tests for application initialization and health endpoint."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from voxguard import __version__
from voxguard.core.config import Settings
from voxguard.main import create_app


def test_app_initialization() -> None:
    """Application initializes cleanly without external API credentials."""
    settings = Settings(_env_file=None, groq_api_key=None)
    application = create_app(settings=settings)

    assert isinstance(application, FastAPI)
    assert application.title == "VoxGuard"
    assert application.version == __version__


def test_health_endpoint_returns_status_and_version() -> None:
    """GET /health returns expected status, app name, version, and environment."""
    settings = Settings(_env_file=None, app_env="test", groq_api_key=None)
    application = create_app(settings=settings)

    with TestClient(application) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "app": "VoxGuard",
        "version": __version__,
        "environment": "test",
    }


def test_unknown_route_returns_clean_json_404() -> None:
    """Unknown routes return clean JSON 404 responses."""
    settings = Settings(_env_file=None, groq_api_key=None)
    application = create_app(settings=settings)

    with TestClient(application) as client:
        response = client.get("/nonexistent")

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_unhandled_exception_returns_clean_500() -> None:
    """Unhandled errors return a generic 500 JSON payload without leaking internals."""
    settings = Settings(_env_file=None, debug=False, groq_api_key=None)
    application = create_app(settings=settings)

    @application.get("/boom")
    def _boom() -> None:
        raise RuntimeError("sensitive internal trace")

    with TestClient(application, raise_server_exceptions=False) as client:
        response = client.get("/boom")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
