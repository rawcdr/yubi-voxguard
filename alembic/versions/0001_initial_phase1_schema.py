"""Initial Phase 1 schema for VoxGuard core domain tables.

Revision ID: 0001_initial_phase1
Revises:
Create Date: 2026-12-03 14:35:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from voxguard.db.base import UTCDateTime

revision: str = "0001_initial_phase1"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create Phase 1 relational tables and indexes."""
    op.create_table(
        "calls",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("external_call_id", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("started_at", UTCDateTime(), nullable=False),
        sa.Column("ended_at", UTCDateTime(), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.Column("idempotency_hash", sa.String(length=64), nullable=True),
        sa.Column("turn_count", sa.Integer(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calls")),
        sa.UniqueConstraint("external_call_id", name=op.f("uq_calls_external_call_id")),
    )
    op.create_index("ix_calls_created_at_id", "calls", ["created_at", "id"], unique=False)
    op.create_index("ix_calls_started_at", "calls", ["started_at"], unique=False)
    op.create_index("ix_calls_status", "calls", ["status"], unique=False)

    op.create_table(
        "policies",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint("version >= 1", name=op.f("ck_policies_version_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_policies")),
        sa.UniqueConstraint("name", "version", name="uq_policies_name_version"),
    )
    op.create_index("ix_policies_enabled", "policies", ["enabled"], unique=False)

    op.create_table(
        "audit_jobs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("call_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.id"],
            name=op.f("fk_audit_jobs_call_id_calls"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_jobs")),
    )
    op.create_index("ix_audit_jobs_call_id", "audit_jobs", ["call_id"], unique=False)
    op.create_index("ix_audit_jobs_status", "audit_jobs", ["status"], unique=False)
    op.create_index(
        "ix_audit_jobs_status_created_at", "audit_jobs", ["status", "created_at"], unique=False
    )

    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("call_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.id"],
            name=op.f("fk_conversations_call_id_calls"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
        sa.UniqueConstraint("call_id", name=op.f("uq_conversations_call_id")),
    )

    op.create_table(
        "evaluation_results",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("call_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name=op.f("ck_evaluation_results_confidence_range"),
        ),
        sa.CheckConstraint(
            "score >= 0.0 AND score <= 1.0",
            name=op.f("ck_evaluation_results_score_range"),
        ),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.id"],
            name=op.f("fk_evaluation_results_call_id_calls"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_results")),
    )
    op.create_index(
        "ix_evaluation_results_call_id", "evaluation_results", ["call_id"], unique=False
    )
    op.create_index("ix_evaluation_results_status", "evaluation_results", ["status"], unique=False)

    op.create_table(
        "conversation_turns",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("conversation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("call_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("timestamp", UTCDateTime(), nullable=False),
        sa.CheckConstraint(
            "sequence_number >= 0",
            name=op.f("ck_conversation_turns_seq_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.id"],
            name=op.f("fk_conversation_turns_call_id_calls"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_conversation_turns_conversation_id_conversations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_turns")),
        sa.UniqueConstraint("call_id", "sequence_number", name="uq_conversation_turns_call_seq"),
    )
    op.create_index(
        "ix_conversation_turns_call_id", "conversation_turns", ["call_id"], unique=False
    )
    op.create_index(
        "ix_conversation_turns_conversation_id",
        "conversation_turns",
        ["conversation_id"],
        unique=False,
    )

    op.create_table(
        "violations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("call_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("policy_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("timestamp", UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.id"],
            name=op.f("fk_violations_call_id_calls"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["policies.id"],
            name=op.f("fk_violations_policy_id_policies"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_violations")),
    )
    op.create_index("ix_violations_call_id", "violations", ["call_id"], unique=False)
    op.create_index("ix_violations_policy_id", "violations", ["policy_id"], unique=False)
    op.create_index("ix_violations_severity", "violations", ["severity"], unique=False)


def downgrade() -> None:
    """Drop Phase 1 relational tables."""
    op.drop_index("ix_violations_severity", table_name="violations")
    op.drop_index("ix_violations_policy_id", table_name="violations")
    op.drop_index("ix_violations_call_id", table_name="violations")
    op.drop_table("violations")

    op.drop_index("ix_conversation_turns_conversation_id", table_name="conversation_turns")
    op.drop_index("ix_conversation_turns_call_id", table_name="conversation_turns")
    op.drop_table("conversation_turns")

    op.drop_index("ix_evaluation_results_status", table_name="evaluation_results")
    op.drop_index("ix_evaluation_results_call_id", table_name="evaluation_results")
    op.drop_table("evaluation_results")

    op.drop_table("conversations")

    op.drop_index("ix_audit_jobs_status_created_at", table_name="audit_jobs")
    op.drop_index("ix_audit_jobs_status", table_name="audit_jobs")
    op.drop_index("ix_audit_jobs_call_id", table_name="audit_jobs")
    op.drop_table("audit_jobs")

    op.drop_index("ix_policies_enabled", table_name="policies")
    op.drop_table("policies")

    op.drop_index("ix_calls_status", table_name="calls")
    op.drop_index("ix_calls_started_at", table_name="calls")
    op.drop_index("ix_calls_created_at_id", table_name="calls")
    op.drop_table("calls")
