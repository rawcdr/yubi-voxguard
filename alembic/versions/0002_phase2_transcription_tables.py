"""Phase 2 schema additions for audio transcription metadata and turn timing/speaker labels.

Revision ID: 0002_phase2_transcription
Revises: 0001_initial_phase1
Create Date: 2026-12-03 16:45:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from voxguard.db.base import UTCDateTime

revision: str = "0002_phase2_transcription"
down_revision: str | Sequence[str] | None = "0001_initial_phase1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add Phase 2 turn timing/diarization columns and transcription_records table."""
    with op.batch_alter_table("conversation_turns") as batch_op:
        batch_op.add_column(sa.Column("start_seconds", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("end_seconds", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("speaker_label", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("confidence", sa.Float(), nullable=True))

    op.create_table(
        "transcription_records",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("call_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("audio_sha256", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("source_format", sa.String(length=32), nullable=True),
        sa.Column("sample_rate_hz", sa.Integer(), nullable=True),
        sa.Column("channels", sa.Integer(), nullable=True),
        sa.Column("diarized", sa.Boolean(), nullable=False),
        sa.Column("segment_count", sa.Integer(), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.id"],
            name=op.f("fk_transcription_records_call_id_calls"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcription_records")),
        sa.UniqueConstraint("call_id", name=op.f("uq_transcription_records_call_id")),
    )
    op.create_index(
        "ix_transcription_records_audio_sha256",
        "transcription_records",
        ["audio_sha256"],
        unique=False,
    )


def downgrade() -> None:
    """Remove Phase 2 transcription tables and turn columns."""
    op.drop_index("ix_transcription_records_audio_sha256", table_name="transcription_records")
    op.drop_table("transcription_records")

    with op.batch_alter_table("conversation_turns") as batch_op:
        batch_op.drop_column("confidence")
        batch_op.drop_column("speaker_label")
        batch_op.drop_column("end_seconds")
        batch_op.drop_column("start_seconds")
