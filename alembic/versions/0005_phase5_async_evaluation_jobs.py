"""Phase 5 schema additions for async evaluation jobs and transactional outbox events.

Revision ID: 0005_phase5_async_eval_jobs
Revises: 0004_phase4_semantic_eval
Create Date: 2026-12-03 18:12:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_phase5_async_eval_jobs"
down_revision: str | Sequence[str] | None = "0004_phase4_semantic_eval"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create evaluation_jobs and outbox_events tables with operational indexes."""
    op.create_table(
        "evaluation_jobs",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "call_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("calls.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "evaluation_mode", sa.String(length=32), nullable=False, server_default="combined"
        ),
        sa.Column("policy_ids", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column(
            "evaluation_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("evaluation_results.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("error_category", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("attempt_count >= 0", name="eval_job_attempt_non_negative"),
        sa.CheckConstraint("max_attempts >= 1", name="eval_job_max_attempts_positive"),
        sa.UniqueConstraint("call_id", "idempotency_key", name="uq_eval_jobs_call_idempotency"),
    )
    op.create_index("ix_eval_jobs_call_id", "evaluation_jobs", ["call_id"])
    op.create_index("ix_eval_jobs_status", "evaluation_jobs", ["status"])
    op.create_index(
        "ix_eval_jobs_status_next_retry", "evaluation_jobs", ["status", "next_retry_at"]
    )
    op.create_index("ix_eval_jobs_status_lease", "evaluation_jobs", ["status", "lease_expires_at"])
    op.create_index("ix_eval_jobs_created_at", "evaluation_jobs", ["created_at"])

    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("aggregate_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("attempt_count >= 0", name="outbox_attempt_non_negative"),
    )
    op.create_index("ix_outbox_status_available", "outbox_events", ["status", "available_at"])
    op.create_index("ix_outbox_aggregate", "outbox_events", ["aggregate_type", "aggregate_id"])


def downgrade() -> None:
    """Drop Phase 5 outbox_events and evaluation_jobs tables."""
    op.drop_index("ix_outbox_aggregate", table_name="outbox_events")
    op.drop_index("ix_outbox_status_available", table_name="outbox_events")
    op.drop_table("outbox_events")

    op.drop_index("ix_eval_jobs_created_at", table_name="evaluation_jobs")
    op.drop_index("ix_eval_jobs_status_lease", table_name="evaluation_jobs")
    op.drop_index("ix_eval_jobs_status_next_retry", table_name="evaluation_jobs")
    op.drop_index("ix_eval_jobs_status", table_name="evaluation_jobs")
    op.drop_index("ix_eval_jobs_call_id", table_name="evaluation_jobs")
    op.drop_table("evaluation_jobs")
