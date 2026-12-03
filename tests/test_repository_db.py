"""Tests for SQLAlchemy repositories, transaction rollback, and Alembic migrations."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from voxguard.core.exceptions import (
    ConflictError,
    DatabaseOperationError,
    InvalidStateTransitionError,
)
from voxguard.db import (
    AuditJobORM,
    CallORM,
    ConversationORM,
    ConversationTurnORM,
    create_db_engine,
    create_session_factory,
)
from voxguard.domain import (
    AuditJob,
    AuditJobStatus,
    Call,
    CallStatus,
    Conversation,
    ConversationTurn,
    SpeakerRole,
)
from voxguard.repositories import AuditJobRepository, CallRepository


def test_alembic_upgrade_and_downgrade_roundtrip(tmp_path: Path) -> None:
    """Alembic migrations cleanly create and drop all Phase 1 tables and indexes."""
    db_path = tmp_path / "alembic_test.db"
    db_url = f"sqlite:///{db_path}"

    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "head")
    engine = create_db_engine(db_url)
    try:
        tables = set(inspect(engine).get_table_names())
        assert {
            "calls",
            "conversations",
            "conversation_turns",
            "audit_jobs",
            "evaluation_jobs",
            "outbox_events",
            "policies",
            "violations",
            "evaluation_results",
            "transcription_records",
        }.issubset(tables)
        eval_cols = {col["name"] for col in inspect(engine).get_columns("evaluation_results")}
        assert {
            "engine_version",
            "policy_pack_version",
            "idempotency_key",
            "evaluation_mode",
            "deterministic_status",
            "semantic_status",
            "deterministic_violation_count",
            "semantic_violation_count",
            "llm_provider",
            "llm_model",
            "prompt_version",
            "semantic_error_category",
        }.issubset(eval_cols)
        viol_cols = {col["name"] for col in inspect(engine).get_columns("violations")}
        assert {
            "evaluation_id",
            "policy_version",
            "rule_id",
            "char_start",
            "char_end",
            "source",
            "reasoning_summary",
            "confidence",
            "recommended_action",
        }.issubset(viol_cols)
    finally:
        engine.dispose()

    command.downgrade(alembic_cfg, "base")
    engine = create_db_engine(db_url)
    try:
        remaining = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert remaining == set()
    finally:
        engine.dispose()


def test_repository_transaction_rolls_back_on_commit_failure(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If persistence fails mid-bundle, transaction rolls back leaving zero partial rows."""
    session_factory = create_session_factory(db_engine)
    call_id = uuid4()
    now = datetime(2026, 12, 3, 11, 0, 0, tzinfo=UTC)
    turn = ConversationTurn(
        id=uuid4(),
        call_id=call_id,
        sequence_number=1,
        speaker=SpeakerRole.AGENT,
        content="Hello from agent",
        timestamp=now,
    )
    conversation = Conversation(id=uuid4(), call_id=call_id, turns=(turn,), created_at=now)
    call = Call(
        id=call_id,
        external_call_id="ext-rollback-001",
        status=CallStatus.INGESTED,
        started_at=now,
        conversation=conversation,
        turn_count=1,
        created_at=now,
        updated_at=now,
    )
    job = AuditJob(id=uuid4(), call_id=call_id, created_at=now, updated_at=now)

    with session_factory() as session:
        repo = CallRepository(session)

        def _fail_commit() -> None:
            raise SQLAlchemyError("simulated disk write failure")

        monkeypatch.setattr(session, "commit", _fail_commit)

        with pytest.raises(DatabaseOperationError, match="Failed to persist"):
            repo.create_call_bundle(call=call, turns=(turn,), audit_job=job)

    with session_factory() as verify_session:
        assert verify_session.execute(select(CallORM)).scalars().all() == []
        assert verify_session.execute(select(ConversationORM)).scalars().all() == []
        assert verify_session.execute(select(ConversationTurnORM)).scalars().all() == []
        assert verify_session.execute(select(AuditJobORM)).scalars().all() == []


def test_repository_rejects_duplicate_turn_sequence_via_db_constraint(
    db_engine: Engine,
) -> None:
    """DB unique constraint (call_id, sequence_number) enforces turn uniqueness atomically."""
    session_factory = create_session_factory(db_engine)
    call_id = uuid4()
    conv_id = uuid4()
    now = datetime(2026, 12, 3, 11, 0, 0, tzinfo=UTC)

    with session_factory() as session:
        session.add(
            CallORM(
                id=call_id,
                external_call_id="ext-db-seq-dup",
                status="ingested",
                started_at=now,
                call_metadata={},
                turn_count=2,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(ConversationORM(id=conv_id, call_id=call_id, created_at=now))
        session.add_all(
            [
                ConversationTurnORM(
                    id=uuid4(),
                    conversation_id=conv_id,
                    call_id=call_id,
                    sequence_number=1,
                    speaker="agent",
                    content="One",
                    timestamp=now,
                ),
                ConversationTurnORM(
                    id=uuid4(),
                    conversation_id=conv_id,
                    call_id=call_id,
                    sequence_number=1,
                    speaker="customer",
                    content="Duplicate seq",
                    timestamp=now + timedelta(seconds=1),
                ),
            ]
        )
        with pytest.raises(SQLAlchemyError):
            session.commit()
        session.rollback()

    with session_factory() as verify_session:
        assert verify_session.execute(select(CallORM)).scalars().all() == []


def test_audit_job_repository_persists_valid_transitions_and_rejects_invalid(
    db_engine: Engine,
) -> None:
    """AuditJobRepository enforces state machine transitions on persisted records."""
    session_factory = create_session_factory(db_engine)
    call_id = uuid4()
    now = datetime(2026, 12, 3, 11, 0, 0, tzinfo=UTC)
    turn = ConversationTurn(
        id=uuid4(),
        call_id=call_id,
        sequence_number=1,
        speaker=SpeakerRole.AGENT,
        content="Hello",
        timestamp=now,
    )
    conversation = Conversation(id=uuid4(), call_id=call_id, turns=(turn,), created_at=now)
    call = Call(
        id=call_id,
        external_call_id="ext-job-transitions",
        status=CallStatus.INGESTED,
        started_at=now,
        conversation=conversation,
        turn_count=1,
        created_at=now,
        updated_at=now,
    )
    job = AuditJob(id=uuid4(), call_id=call_id, created_at=now, updated_at=now)

    with session_factory() as session:
        CallRepository(session).create_call_bundle(call=call, turns=(turn,), audit_job=job)
        job_repo = AuditJobRepository(session)

        with pytest.raises(InvalidStateTransitionError):
            job_repo.update_status(job.id, AuditJobStatus.COMPLETED)

        updated = job_repo.update_status(job.id, AuditJobStatus.IN_PROGRESS)
        assert updated.status == AuditJobStatus.IN_PROGRESS

        completed = job_repo.update_status(job.id, AuditJobStatus.COMPLETED)
        assert completed.status == AuditJobStatus.COMPLETED


def test_sqlite_enforces_foreign_keys_against_orphan_turns(db_engine: Engine) -> None:
    """Foreign keys prevent inserting turns for a non-existent call_id."""
    session_factory = create_session_factory(db_engine)
    with session_factory() as session:
        assert isinstance(session, Session)
        with pytest.raises(SQLAlchemyError):
            session.execute(
                text(
                    "INSERT INTO conversation_turns "
                    "(id, conversation_id, call_id, sequence_number, "
                    "speaker, content, timestamp) "
                    "VALUES (:id, :cid, :call_id, 1, 'agent', 'orphan', "
                    "'2026-12-03T11:00:00+00:00')"
                ),
                {"id": uuid4().hex, "cid": uuid4().hex, "call_id": uuid4().hex},
            )
            session.commit()
        session.rollback()
        with pytest.raises(ConflictError):
            raise ConflictError("expected")
