"""SQLAlchemy 2.x ORM models for VoxGuard relational schema."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from voxguard.db.base import Base, UTCDateTime


class CallORM(Base):
    """Relational table storing voice call metadata and ingestion state."""

    __tablename__ = "calls"
    __table_args__ = (
        Index("ix_calls_status", "status"),
        Index("ix_calls_started_at", "started_at"),
        Index("ix_calls_created_at_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    external_call_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    call_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON(), nullable=False, default=dict
    )
    idempotency_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    turn_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    conversation: Mapped["ConversationORM | None"] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
        uselist=False,
    )
    turns: Mapped[list["ConversationTurnORM"]] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
        order_by="ConversationTurnORM.sequence_number",
    )
    audit_jobs: Mapped[list["AuditJobORM"]] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
    )
    evaluation_jobs: Mapped[list["EvaluationJobORM"]] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
    )
    violations: Mapped[list["ViolationORM"]] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
    )
    evaluation_results: Mapped[list["EvaluationResultORM"]] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
    )
    transcription_record: Mapped["TranscriptionRecordORM | None"] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
        uselist=False,
    )


class ConversationORM(Base):
    """Relational table representing a call's structured conversation container."""

    __tablename__ = "conversations"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    call_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    call: Mapped[CallORM] = relationship(back_populates="conversation")
    turns: Mapped[list["ConversationTurnORM"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="ConversationTurnORM.sequence_number",
    )


class ConversationTurnORM(Base):
    """Relational table storing immutable ordered speaker turns."""

    __tablename__ = "conversation_turns"
    __table_args__ = (
        UniqueConstraint("call_id", "sequence_number", name="uq_conversation_turns_call_seq"),
        CheckConstraint("sequence_number >= 0", name="seq_non_negative"),
        Index("ix_conversation_turns_call_id", "call_id"),
        Index("ix_conversation_turns_conversation_id", "conversation_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    conversation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    call_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    start_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    speaker_label: Mapped[str | None] = mapped_column(String(128), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    conversation: Mapped[ConversationORM] = relationship(back_populates="turns")
    call: Mapped[CallORM] = relationship(back_populates="turns")


class AuditJobORM(Base):
    """Relational table tracking call audit job lifecycle."""

    __tablename__ = "audit_jobs"
    __table_args__ = (
        Index("ix_audit_jobs_call_id", "call_id"),
        Index("ix_audit_jobs_status", "status"),
        Index("ix_audit_jobs_status_created_at", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    call_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    call: Mapped[CallORM] = relationship(back_populates="audit_jobs")


class PolicyORM(Base):
    """Relational table storing versioned safety policies."""

    __tablename__ = "policies"
    __table_args__ = (
        UniqueConstraint("name", "version", name="uq_policies_name_version"),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("ix_policies_enabled", "enabled"),
        Index("ix_policies_category", "category"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(
        String(64), nullable=False, default="conversational_policy"
    )
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    rule_config: Mapped[list[dict[str, Any]]] = mapped_column(JSON(), nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    violations: Mapped[list["ViolationORM"]] = relationship(back_populates="policy")


class ViolationORM(Base):
    """Relational table storing detected policy breaches."""

    __tablename__ = "violations"
    __table_args__ = (
        UniqueConstraint("evaluation_id", "fingerprint", name="uq_violations_eval_fingerprint"),
        Index("ix_violations_call_id", "call_id"),
        Index("ix_violations_policy_id", "policy_id"),
        Index("ix_violations_severity", "severity"),
        Index("ix_violations_evaluation_id", "evaluation_id"),
        Index("ix_violations_fingerprint", "fingerprint"),
        Index("ix_violations_source", "source"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    call_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
    )
    evaluation_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_results.id", ondelete="CASCADE"),
        nullable=True,
    )
    policy_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("policies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    rule_id: Mapped[str] = mapped_column(String(128), nullable=False, default="unspecified")
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="deterministic")
    turn_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversation_turns.id", ondelete="SET NULL"),
        nullable=True,
    )
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence: Mapped[str] = mapped_column(Text, nullable=False)
    reasoning_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    recommended_action: Mapped[str | None] = mapped_column(String(255), nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    call: Mapped[CallORM] = relationship(back_populates="violations")
    policy: Mapped[PolicyORM] = relationship(back_populates="violations")
    evaluation: Mapped["EvaluationResultORM | None"] = relationship(back_populates="violations")


class EvaluationResultORM(Base):
    """Relational table storing call safety evaluation summary scores."""

    __tablename__ = "evaluation_results"
    __table_args__ = (
        UniqueConstraint("call_id", "idempotency_key", name="uq_eval_results_call_idempotency"),
        CheckConstraint("score >= 0.0 AND score <= 1.0", name="score_range"),
        CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="confidence_range"),
        Index("ix_evaluation_results_call_id", "call_id"),
        Index("ix_evaluation_results_status", "status"),
        Index("ix_evaluation_results_idempotency_key", "idempotency_key"),
        Index("ix_evaluation_results_evaluation_mode", "evaluation_mode"),
        Index("ix_evaluation_results_semantic_status", "semantic_status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    call_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    engine_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default="phase3-deterministic-v1"
    )
    policy_pack_version: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    evaluated_policy_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    violation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    evaluation_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="deterministic_only"
    )
    deterministic_status: Mapped[str] = mapped_column(String(32), nullable=False, default="passed")
    semantic_status: Mapped[str] = mapped_column(String(32), nullable=False, default="skipped")
    deterministic_violation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    semantic_violation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    llm_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    semantic_error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    call: Mapped[CallORM] = relationship(back_populates="evaluation_results")
    violations: Mapped[list[ViolationORM]] = relationship(
        back_populates="evaluation",
        cascade="all, delete-orphan",
    )


class TranscriptionRecordORM(Base):
    """Relational table storing normalized STT metadata and raw text for audio calls."""

    __tablename__ = "transcription_records"
    __table_args__ = (Index("ix_transcription_records_audio_sha256", "audio_sha256"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    call_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    audio_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_format: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sample_rate_hz: Mapped[int | None] = mapped_column(Integer, nullable=True)
    channels: Mapped[int | None] = mapped_column(Integer, nullable=True)
    diarized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    call: Mapped[CallORM] = relationship(back_populates="transcription_record")


class EvaluationJobORM(Base):
    """Relational table storing authoritative async evaluation job state and leases."""

    __tablename__ = "evaluation_jobs"
    __table_args__ = (
        UniqueConstraint("call_id", "idempotency_key", name="uq_eval_jobs_call_idempotency"),
        CheckConstraint("attempt_count >= 0", name="eval_job_attempt_non_negative"),
        CheckConstraint("max_attempts >= 1", name="eval_job_max_attempts_positive"),
        Index("ix_eval_jobs_call_id", "call_id"),
        Index("ix_eval_jobs_status", "status"),
        Index("ix_eval_jobs_status_next_retry", "status", "next_retry_at"),
        Index("ix_eval_jobs_status_lease", "status", "lease_expires_at"),
        Index("ix_eval_jobs_created_at", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    call_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("calls.id", ondelete="CASCADE"),
        nullable=False,
    )
    evaluation_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="combined")
    policy_ids: Mapped[list[str] | None] = mapped_column(JSON(), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    evaluation_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_results.id", ondelete="SET NULL"),
        nullable=True,
    )
    error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    call: Mapped[CallORM] = relationship(back_populates="evaluation_jobs")


class OutboxEventORM(Base):
    """Transactional outbox table guaranteeing durable broker dispatch without dual writes."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint("attempt_count >= 0", name="outbox_attempt_non_negative"),
        Index("ix_outbox_status_available", "status", "available_at"),
        Index("ix_outbox_aggregate", "aggregate_type", "aggregate_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON(), nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
