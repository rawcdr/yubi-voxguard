"""FastAPI dependency injection providers for sessions, repositories, and services."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker

from voxguard.repositories.audit_job_repository import AuditJobRepository
from voxguard.repositories.call_repository import CallRepository
from voxguard.services.ingestion_service import CallIngestionService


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


def get_ingestion_service(
    call_repo: Annotated[CallRepository, Depends(get_call_repository)],
    audit_job_repo: Annotated[AuditJobRepository, Depends(get_audit_job_repository)],
) -> CallIngestionService:
    """Provide CallIngestionService wired with request repositories."""
    return CallIngestionService(
        call_repository=call_repo,
        audit_job_repository=audit_job_repo,
    )
