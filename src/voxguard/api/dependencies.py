"""FastAPI dependency injection providers for sessions, repositories, and services."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from redis import Redis
from sqlalchemy.orm import Session, sessionmaker

from voxguard.audio import AudioProcessor, FFmpegAudioProcessor
from voxguard.core.config import Settings, get_settings
from voxguard.llm import GroqLLMJudgeProvider, LLMJudgeProvider
from voxguard.repositories.audit_job_repository import AuditJobRepository
from voxguard.repositories.call_repository import CallRepository
from voxguard.repositories.dashboard_repository import DashboardRepository
from voxguard.repositories.evaluation_job_repository import EvaluationJobRepository
from voxguard.repositories.evaluation_repository import EvaluationRepository
from voxguard.repositories.policy_repository import PolicyRepository
from voxguard.services.audio_transcription_service import AudioTranscriptionService
from voxguard.services.dashboard_service import DashboardService
from voxguard.services.evaluation_job_service import EvaluationJobService
from voxguard.services.evaluation_service import EvaluationService
from voxguard.services.ingestion_service import CallIngestionService
from voxguard.transcription import GroqTranscriptionProvider, TranscriptionProvider
from voxguard.workers.celery_app import celery_app
from voxguard.workers.dispatcher import (
    CeleryJobPublisher,
    JobPublisher,
    OutboxDispatcherService,
)
from voxguard.workers.redis_infra import create_redis_client


def get_db_session(request: Request) -> Iterator[Session]:
    """Yield a request-scoped SQLAlchemy Session with clean teardown."""
    session_factory: sessionmaker[Session] = request.app.state.session_factory
    session = session_factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_call_repository(
    session: Annotated[Session, Depends(get_db_session)],
) -> CallRepository:
    """Provide CallRepository bound to the current DB session."""
    return CallRepository(session)


def get_audit_job_repository(
    session: Annotated[Session, Depends(get_db_session)],
) -> AuditJobRepository:
    """Provide AuditJobRepository bound to the current DB session."""
    return AuditJobRepository(session)


def get_policy_repository(
    session: Annotated[Session, Depends(get_db_session)],
) -> PolicyRepository:
    """Provide PolicyRepository bound to the current DB session."""
    return PolicyRepository(session)


def get_evaluation_repository(
    session: Annotated[Session, Depends(get_db_session)],
) -> EvaluationRepository:
    """Provide EvaluationRepository bound to the current DB session."""
    return EvaluationRepository(session)


def get_evaluation_job_repository(
    session: Annotated[Session, Depends(get_db_session)],
) -> EvaluationJobRepository:
    """Provide EvaluationJobRepository bound to the current DB session."""
    return EvaluationJobRepository(session)


def get_redis_client(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> Redis:
    """Provide timeout-bounded Redis client stored on app state when available."""
    client: Redis | None = getattr(request.app.state, "redis_client", None)
    if client is not None:
        return client
    return create_redis_client(settings)


def get_job_publisher(
    settings: Annotated[Settings, Depends(get_settings)],
) -> JobPublisher:
    """Provide CeleryJobPublisher configured for the evaluation queue."""
    return CeleryJobPublisher(celery_app, queue_name=settings.evaluation_queue_name)


def get_ingestion_service(
    call_repo: Annotated[CallRepository, Depends(get_call_repository)],
    audit_job_repo: Annotated[AuditJobRepository, Depends(get_audit_job_repository)],
) -> CallIngestionService:
    """Provide CallIngestionService wired with request repositories."""
    return CallIngestionService(
        call_repository=call_repo,
        audit_job_repository=audit_job_repo,
    )


def get_audio_processor() -> AudioProcessor:
    """Provide AudioProcessor implementation."""
    return FFmpegAudioProcessor()


def get_transcription_provider(
    settings: Annotated[Settings, Depends(get_settings)],
) -> TranscriptionProvider:
    """Provide GroqTranscriptionProvider configured from application settings."""
    api_key = (
        settings.groq_api_key.get_secret_value()
        if settings.has_groq_api_key and settings.groq_api_key is not None
        else None
    )
    return GroqTranscriptionProvider(
        api_key=api_key,
        model=settings.groq_stt_model,
        timeout_seconds=settings.transcription_timeout_seconds,
        max_retries=settings.transcription_max_retries,
    )


def get_audio_transcription_service(
    settings: Annotated[Settings, Depends(get_settings)],
    call_repo: Annotated[CallRepository, Depends(get_call_repository)],
    audit_job_repo: Annotated[AuditJobRepository, Depends(get_audit_job_repository)],
    audio_processor: Annotated[AudioProcessor, Depends(get_audio_processor)],
    transcription_provider: Annotated[TranscriptionProvider, Depends(get_transcription_provider)],
) -> AudioTranscriptionService:
    """Provide AudioTranscriptionService wired with request dependencies."""
    return AudioTranscriptionService(
        settings=settings,
        call_repository=call_repo,
        audit_job_repository=audit_job_repo,
        audio_processor=audio_processor,
        transcription_provider=transcription_provider,
    )


def get_llm_judge_provider(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LLMJudgeProvider:
    """Provide GroqLLMJudgeProvider configured from application settings."""
    api_key = (
        settings.groq_api_key.get_secret_value()
        if settings.has_groq_api_key and settings.groq_api_key is not None
        else None
    )
    return GroqLLMJudgeProvider(
        api_key=api_key,
        model=settings.groq_llm_model,
        timeout_seconds=settings.llm_evaluation_timeout_seconds,
        max_retries=settings.llm_evaluation_max_retries,
        temperature=settings.llm_evaluation_temperature,
        max_tokens=settings.llm_evaluation_max_tokens,
        max_transcript_chars=settings.llm_evaluation_max_transcript_chars,
    )


def get_evaluation_service(
    settings: Annotated[Settings, Depends(get_settings)],
    call_repo: Annotated[CallRepository, Depends(get_call_repository)],
    policy_repo: Annotated[PolicyRepository, Depends(get_policy_repository)],
    evaluation_repo: Annotated[EvaluationRepository, Depends(get_evaluation_repository)],
    llm_provider: Annotated[LLMJudgeProvider, Depends(get_llm_judge_provider)],
) -> EvaluationService:
    """Provide EvaluationService wired with repositories and LLM judge provider."""
    return EvaluationService(
        call_repository=call_repo,
        policy_repository=policy_repo,
        evaluation_repository=evaluation_repo,
        llm_provider=llm_provider,
        prompt_version=settings.llm_prompt_version,
        max_sync_semantic_failures=settings.sync_semantic_failure_streak_limit,
    )


def get_outbox_dispatcher(
    settings: Annotated[Settings, Depends(get_settings)],
    job_repo: Annotated[EvaluationJobRepository, Depends(get_evaluation_job_repository)],
    publisher: Annotated[JobPublisher, Depends(get_job_publisher)],
) -> OutboxDispatcherService:
    """Provide OutboxDispatcherService wired with DB repository and broker publisher."""
    return OutboxDispatcherService(
        job_repository=job_repo,
        publisher=publisher,
        retry_base_seconds=settings.evaluation_job_retry_base_seconds,
        max_outbox_attempts=settings.outbox_max_attempts,
    )


def get_evaluation_job_service(
    settings: Annotated[Settings, Depends(get_settings)],
    call_repo: Annotated[CallRepository, Depends(get_call_repository)],
    policy_repo: Annotated[PolicyRepository, Depends(get_policy_repository)],
    job_repo: Annotated[EvaluationJobRepository, Depends(get_evaluation_job_repository)],
    dispatcher: Annotated[OutboxDispatcherService, Depends(get_outbox_dispatcher)],
) -> EvaluationJobService:
    """Provide EvaluationJobService wired with outbox dispatcher."""
    return EvaluationJobService(
        call_repository=call_repo,
        policy_repository=policy_repo,
        job_repository=job_repo,
        dispatcher=dispatcher,
        default_max_attempts=settings.evaluation_job_max_attempts,
    )


def get_dashboard_repository(
    session: Annotated[Session, Depends(get_db_session)],
) -> DashboardRepository:
    """Provide DashboardRepository bound to the current DB session."""
    return DashboardRepository(session)


def get_dashboard_service(
    settings: Annotated[Settings, Depends(get_settings)],
    session: Annotated[Session, Depends(get_db_session)],
    dashboard_repo: Annotated[DashboardRepository, Depends(get_dashboard_repository)],
    redis_client: Annotated[Redis, Depends(get_redis_client)],
) -> DashboardService:
    """Provide DashboardService wired with read-only repository and Redis client."""
    return DashboardService(
        session=session,
        repository=dashboard_repo,
        redis_client=redis_client,
        settings=settings,
    )
