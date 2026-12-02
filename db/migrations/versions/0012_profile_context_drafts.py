"""Add drafts and idempotency receipts for editing the profile context."""

import sqlalchemy as sa
from alembic import op

revision = "0012_profile_context_drafts"
down_revision = "0011_profile_context"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "profile_context_drafts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("base_snapshot_id", sa.String(36), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("session_id", "id", name="uq_profile_context_drafts_owner_id"),
        sa.ForeignKeyConstraint(
            ["session_id", "base_snapshot_id"],
            ["financial_snapshots.session_id", "financial_snapshots.id"],
            name="fk_profile_context_drafts_snapshot_owner",
        ),
        sa.CheckConstraint("base_version >= 1", name="ck_profile_context_drafts_base_version"),
        sa.CheckConstraint(
            "status IN ('pending', 'committed', 'expired')",
            name="ck_profile_context_drafts_status",
        ),
    )
    op.create_table(
        "profile_context_idempotency",
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("draft_id", sa.String(36), nullable=False),
        sa.Column("receipt_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("session_id", "request_key", name="pk_profile_context_idempotency"),
        sa.ForeignKeyConstraint(
            ["session_id", "draft_id"],
            ["profile_context_drafts.session_id", "profile_context_drafts.id"],
            name="fk_profile_context_idempotency_draft_owner",
        ),
    )


def downgrade() -> None:
    op.drop_table("profile_context_idempotency")
    op.drop_table("profile_context_drafts")
