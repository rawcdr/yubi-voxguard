"""Phase 3 schema additions for policy rule configs, violation offsets, and idempotent evaluations.

Revision ID: 0003_phase3_policy_evaluation
Revises: 0002_phase2_transcription
Create Date: 2026-12-03 17:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_phase3_policy_evaluation"
down_revision: str | Sequence[str] | None = "0002_phase2_transcription"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Extend policies, evaluation_results, and violations for Phase 3 safety engine."""
    with op.batch_alter_table("policies") as batch_op:
        batch_op.add_column(
            sa.Column(
                "category",
                sa.String(length=64),
                nullable=False,
                server_default="conversational_policy",
            )
        )
        batch_op.add_column(
            sa.Column("rule_config", sa.JSON(), nullable=False, server_default="[]")
        )
        batch_op.create_index("ix_policies_category", ["category"], unique=False)

    with op.batch_alter_table("evaluation_results") as batch_op:
        batch_op.add_column(
            sa.Column(
                "engine_version",
                sa.String(length=64),
                nullable=False,
                server_default="phase3-deterministic-v1",
            )
        )
        batch_op.add_column(
            sa.Column(
                "policy_pack_version",
                sa.String(length=64),
                nullable=False,
                server_default="",
            )
        )
        batch_op.add_column(
            sa.Column(
                "evaluated_policy_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )
        batch_op.add_column(
            sa.Column("violation_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("idempotency_key", sa.String(length=64), nullable=False, server_default="")
        )
        batch_op.add_column(sa.Column("error", sa.Text(), nullable=True))
        batch_op.create_index(
            "ix_evaluation_results_idempotency_key",
            ["idempotency_key"],
            unique=False,
        )
        batch_op.create_unique_constraint(
            "uq_eval_results_call_idempotency",
            ["call_id", "idempotency_key"],
        )

    with op.batch_alter_table("violations") as batch_op:
        batch_op.add_column(sa.Column("evaluation_id", sa.Uuid(as_uuid=True), nullable=True))
        batch_op.add_column(
            sa.Column("policy_version", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.add_column(
            sa.Column(
                "rule_id",
                sa.String(length=128),
                nullable=False,
                server_default="unspecified",
            )
        )
        batch_op.add_column(sa.Column("turn_id", sa.Uuid(as_uuid=True), nullable=True))
        batch_op.add_column(sa.Column("char_start", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("char_end", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column("fingerprint", sa.String(length=64), nullable=False, server_default="")
        )
        batch_op.create_foreign_key(
            op.f("fk_violations_evaluation_id_evaluation_results"),
            "evaluation_results",
            ["evaluation_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.create_foreign_key(
            op.f("fk_violations_turn_id_conversation_turns"),
            "conversation_turns",
            ["turn_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_violations_evaluation_id", ["evaluation_id"], unique=False)
        batch_op.create_index("ix_violations_fingerprint", ["fingerprint"], unique=False)
        batch_op.create_unique_constraint(
            "uq_violations_eval_fingerprint",
            ["evaluation_id", "fingerprint"],
        )


def downgrade() -> None:
    """Revert Phase 3 extensions from violations, evaluation_results, and policies."""
    with op.batch_alter_table("violations") as batch_op:
        batch_op.drop_constraint("uq_violations_eval_fingerprint", type_="unique")
        batch_op.drop_index("ix_violations_fingerprint")
        batch_op.drop_index("ix_violations_evaluation_id")
        batch_op.drop_constraint(
            op.f("fk_violations_turn_id_conversation_turns"), type_="foreignkey"
        )
        batch_op.drop_constraint(
            op.f("fk_violations_evaluation_id_evaluation_results"), type_="foreignkey"
        )
        batch_op.drop_column("fingerprint")
        batch_op.drop_column("char_end")
        batch_op.drop_column("char_start")
        batch_op.drop_column("turn_id")
        batch_op.drop_column("rule_id")
        batch_op.drop_column("policy_version")
        batch_op.drop_column("evaluation_id")

    with op.batch_alter_table("evaluation_results") as batch_op:
        batch_op.drop_constraint("uq_eval_results_call_idempotency", type_="unique")
        batch_op.drop_index("ix_evaluation_results_idempotency_key")
        batch_op.drop_column("error")
        batch_op.drop_column("idempotency_key")
        batch_op.drop_column("violation_count")
        batch_op.drop_column("evaluated_policy_count")
        batch_op.drop_column("policy_pack_version")
        batch_op.drop_column("engine_version")

    with op.batch_alter_table("policies") as batch_op:
        batch_op.drop_index("ix_policies_category")
        batch_op.drop_column("rule_config")
        batch_op.drop_column("category")
