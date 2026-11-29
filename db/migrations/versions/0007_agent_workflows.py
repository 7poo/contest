"""Persist session-scoped planning workflow state with optimistic revisions."""

import sqlalchemy as sa
from alembic import op

revision = "0007_agent_workflows"
down_revision = "0006_dwh_star_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_workflows",
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("workflow_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("state_json", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"], ["sessions.id"], name="fk_agent_workflows_session"
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "snapshot_id"],
            ["financial_snapshots.session_id", "financial_snapshots.id"],
            name="fk_agent_workflows_snapshot_owner",
        ),
        sa.PrimaryKeyConstraint("session_id", name="pk_agent_workflows"),
        sa.UniqueConstraint("workflow_id", name="uq_agent_workflows_workflow_id"),
        sa.CheckConstraint(
            "base_version >= 1", name="ck_agent_workflows_base_version"
        ),
        sa.CheckConstraint("revision >= 0", name="ck_agent_workflows_revision"),
        sa.CheckConstraint(
            "status IN ('collecting', 'comparison_ready', 'awaiting_confirmation', 'completed')",
            name="ck_agent_workflows_status",
        ),
    )


def downgrade() -> None:
    op.drop_table("agent_workflows")
