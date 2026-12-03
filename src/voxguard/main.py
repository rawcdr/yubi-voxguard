"""FastAPI application entrypoint for VoxGuard."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from voxguard import __version__
from voxguard.api.routes import health_router
from voxguard.core.config import Settings, get_settings
from voxguard.core.logging import configure_logging

logger = logging.getLogger(__name__)


def _register_exception_handlers(app: FastAPI) -> None:
    """Register clean JSON exception handlers for the application."""

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": "Request validation error", "errors": exc.errors()},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled application error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error"},
        )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the VoxGuard FastAPI application."""
    resolved_settings = settings if settings is not None else get_settings()
    secrets = (
        (resolved_settings.groq_api_key.get_secret_value(),)
        if resolved_settings.has_groq_api_key and resolved_settings.groq_api_key is not None
        else ()
    )
    configure_logging(log_level=resolved_settings.log_level, secrets=secrets)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Starting %s v%s (env=%s, groq_configured=%s)",
            resolved_settings.app_name,
            __version__,
            resolved_settings.app_env,
            resolved_settings.has_groq_api_key,
        )
        yield
        logger.info("Shutting down %s", resolved_settings.app_name)

    application = FastAPI(
        title=resolved_settings.app_name,
        version=__version__,
        debug=resolved_settings.debug,
        lifespan=lifespan,
    )
    application.dependency_overrides[get_settings] = lambda: resolved_settings
    _register_exception_handlers(application)
    application.include_router(health_router)
    return application


app = create_app()
