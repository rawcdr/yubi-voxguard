"""Phase 4 schema additions for LLM semantic evaluation metadata and finding attribution.

Revision ID: 0004_phase4_semantic_eval
Revises: 0003_phase3_policy_evaluation
Create Date: 2026-12-03 17:55:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_phase4_semantic_eval"
down_revision: str | Sequence[str] | None = "0003_phase3_policy_evaluation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Extend violations and evaluation_results for Phase 4 semantic auditability."""
    with op.batch_alter_table("violations") as batch_op:
        batch_op.add_column(
            sa.Column(
                "source",
                sa.String(length=32),
                nullable=False,
                server_default="deterministic",
            )
        )
        batch_op.add_column(sa.Column("reasoning_summary", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("confidence", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("recommended_action", sa.String(length=255), nullable=True))
        batch_op.create_index("ix_violations_source", ["source"], unique=False)

    with op.batch_alter_table("evaluation_results") as batch_op:
        batch_op.add_column(
            sa.Column(
                "evaluation_mode",
                sa.String(length=32),
                nullable=False,
                server_default="deterministic_only",
            )
        )
        batch_op.add_column(
            sa.Column(
                "deterministic_status",
                sa.String(length=32),
                nullable=False,
                server_default="passed",
            )
        )
        batch_op.add_column(
            sa.Column(
                "semantic_status",
                sa.String(length=32),
                nullable=False,
                server_default="skipped",
            )
        )
        batch_op.add_column(
            sa.Column(
                "deterministic_violation_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )
        batch_op.add_column(
            sa.Column(
                "semantic_violation_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )
        batch_op.add_column(sa.Column("llm_provider", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("llm_model", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("prompt_version", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("semantic_error_category", sa.String(length=64), nullable=True)
        )
        batch_op.create_index(
            "ix_evaluation_results_evaluation_mode",
            ["evaluation_mode"],
            unique=False,
        )
        batch_op.create_index(
            "ix_evaluation_results_semantic_status",
            ["semantic_status"],
            unique=False,
        )


def downgrade() -> None:
    """Revert Phase 4 semantic evaluation columns and indexes."""
    with op.batch_alter_table("evaluation_results") as batch_op:
        batch_op.drop_index("ix_evaluation_results_semantic_status")
        batch_op.drop_index("ix_evaluation_results_evaluation_mode")
        batch_op.drop_column("semantic_error_category")
        batch_op.drop_column("prompt_version")
        batch_op.drop_column("llm_model")
        batch_op.drop_column("llm_provider")
        batch_op.drop_column("semantic_violation_count")
        batch_op.drop_column("deterministic_violation_count")
        batch_op.drop_column("semantic_status")
        batch_op.drop_column("deterministic_status")
        batch_op.drop_column("evaluation_mode")

    with op.batch_alter_table("violations") as batch_op:
        batch_op.drop_index("ix_violations_source")
        batch_op.drop_column("recommended_action")
        batch_op.drop_column("confidence")
        batch_op.drop_column("reasoning_summary")
        batch_op.drop_column("source")
