"""FastAPI application entrypoint for VoxGuard."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import Engine

from voxguard import __version__
from voxguard.api.middleware import CorrelationIdMiddleware
from voxguard.api.routes import (
    audit_jobs_router,
    calls_router,
    dashboard_router,
    evaluation_jobs_router,
    evaluations_router,
    health_router,
    policies_router,
)
from voxguard.core.config import Settings, get_settings
from voxguard.core.exceptions import (
    AudioProcessingError,
    ConflictError,
    DatabaseOperationError,
    DomainValidationError,
    EntityNotFoundError,
    InvalidStateTransitionError,
    PayloadTooLargeError,
    TranscriptionProviderError,
    UnsupportedMediaError,
)
from voxguard.core.logging import configure_logging, get_correlation_id
from voxguard.db.session import create_db_engine, create_session_factory
from voxguard.workers.redis_infra import create_redis_client

logger = logging.getLogger(__name__)


def _register_exception_handlers(app: FastAPI) -> None:
    """Register clean JSON exception handlers for domain, validation, and server errors."""

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "detail": "Request validation error",
                "correlation_id": get_correlation_id(),
                "errors": jsonable_encoder(exc.errors()),
            },
        )

    @app.exception_handler(DomainValidationError)
    async def domain_validation_handler(
        _request: Request, exc: DomainValidationError
    ) -> JSONResponse:
        logger.warning(
            "Domain validation failed",
            extra={"event": "domain.validation_error", "error": exc.message},
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": exc.message, "correlation_id": get_correlation_id()},
        )

    @app.exception_handler(EntityNotFoundError)
    async def not_found_handler(_request: Request, exc: EntityNotFoundError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": exc.message, "correlation_id": get_correlation_id()},
        )

    @app.exception_handler(ConflictError)
    async def conflict_handler(_request: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": exc.message, "correlation_id": get_correlation_id()},
        )

    @app.exception_handler(InvalidStateTransitionError)
    async def invalid_transition_handler(
        _request: Request, exc: InvalidStateTransitionError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": exc.message, "correlation_id": get_correlation_id()},
        )

    @app.exception_handler(UnsupportedMediaError)
    async def unsupported_media_handler(
        _request: Request, exc: UnsupportedMediaError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            content={"detail": exc.message, "correlation_id": get_correlation_id()},
        )

    @app.exception_handler(PayloadTooLargeError)
    async def payload_too_large_handler(
        _request: Request, exc: PayloadTooLargeError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            content={"detail": exc.message, "correlation_id": get_correlation_id()},
        )

    @app.exception_handler(AudioProcessingError)
    async def audio_processing_handler(
        _request: Request, exc: AudioProcessingError
    ) -> JSONResponse:
        logger.warning(
            "Audio processing failed",
            extra={"event": "audio.processing_error", "error": exc.message},
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": exc.message, "correlation_id": get_correlation_id()},
        )

    @app.exception_handler(TranscriptionProviderError)
    async def transcription_provider_handler(
        _request: Request, exc: TranscriptionProviderError
    ) -> JSONResponse:
        logger.error(
            "Transcription provider failure",
            extra={
                "event": "transcription.provider_error",
                "error_code": exc.error_code,
                "status_code": exc.status_code,
            },
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message, "correlation_id": get_correlation_id()},
        )

    @app.exception_handler(DatabaseOperationError)
    async def database_error_handler(
        _request: Request, exc: DatabaseOperationError
    ) -> JSONResponse:
        logger.error(
            "Database operation failed",
            extra={
                "event": "database.error",
                "error_type": exc.details.get("error_type", "DatabaseOperationError"),
            },
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Database operation failed", "correlation_id": get_correlation_id()},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled application error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error"},
        )


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
) -> FastAPI:
    """Create and configure the VoxGuard FastAPI application."""
    resolved_settings = settings if settings is not None else get_settings()
    secret_values: list[str] = []
    if resolved_settings.has_groq_api_key and resolved_settings.groq_api_key is not None:
        secret_values.append(resolved_settings.groq_api_key.get_secret_value())
    if resolved_settings.dashboard_admin_password is not None:
        secret_values.append(resolved_settings.dashboard_admin_password.get_secret_value())
    if resolved_settings.dashboard_session_secret is not None:
        secret_values.append(resolved_settings.dashboard_session_secret.get_secret_value())
    secret_values.extend(resolved_settings.previous_session_secrets)
    configure_logging(log_level=resolved_settings.log_level, secrets=tuple(secret_values))

    owns_engine = engine is None
    db_engine = (
        engine
        if engine is not None
        else create_db_engine(
            resolved_settings.database_url,
            pool_size=resolved_settings.database_pool_size,
            max_overflow=resolved_settings.database_max_overflow,
            pool_timeout=resolved_settings.database_pool_timeout_seconds,
        )
    )
    session_factory = create_session_factory(db_engine)
    redis_client = create_redis_client(resolved_settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Starting %s v%s",
            resolved_settings.app_name,
            __version__,
            extra={
                "event": "app.startup",
                "environment": resolved_settings.app_env,
                "groq_configured": resolved_settings.has_groq_api_key,
            },
        )
        yield
        logger.info(
            "Shutting down %s",
            resolved_settings.app_name,
            extra={"event": "app.shutdown"},
        )
        try:
            redis_client.close()
        except Exception:
            logger.debug("Redis close failed during app shutdown")
        if owns_engine:
            db_engine.dispose()

    application = FastAPI(
        title=resolved_settings.app_name,
        version=__version__,
        debug=resolved_settings.debug,
        lifespan=lifespan,
    )
    application.state.engine = db_engine
    application.state.session_factory = session_factory
    application.state.redis_client = redis_client
    application.dependency_overrides[get_settings] = lambda: resolved_settings
    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Correlation-ID", "X-CSRF-Token"],
    )
    application.add_middleware(CorrelationIdMiddleware)
    _register_exception_handlers(application)
    application.include_router(health_router)
    application.include_router(calls_router)
    application.include_router(audit_jobs_router)
    application.include_router(evaluation_jobs_router)
    application.include_router(evaluations_router)
    application.include_router(policies_router)
    application.include_router(dashboard_router)
    return application


app = create_app()
