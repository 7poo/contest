"""Initial PostgreSQL release schema; does not change the local SQLite database."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("current_snapshot_id", sa.String(36)),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version >= 1", name="ck_sessions_version"),
        sa.CheckConstraint("status IN ('active', 'expired')", name="ck_sessions_status"),
    )
    op.create_table(
        "financial_snapshots",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("balance_vnd", sa.BigInteger(), nullable=False),
        sa.Column("reserve_vnd", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("session_id", "version", name="uq_financial_snapshots_session_version"),
        sa.UniqueConstraint("session_id", "id", name="uq_financial_snapshots_owner_id"),
        sa.CheckConstraint("version >= 1", name="ck_financial_snapshots_version"),
        sa.CheckConstraint("balance_vnd >= 0", name="ck_financial_snapshots_balance"),
        sa.CheckConstraint("reserve_vnd >= 0", name="ck_financial_snapshots_reserve"),
    )
    op.create_index("ix_financial_snapshots_session", "financial_snapshots", ["session_id"])
    op.create_table(
        "cashflow_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("snapshot_id", sa.String(36), sa.ForeignKey("financial_snapshots.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("recurrence", sa.String(16), nullable=False, server_default="none"),
        sa.Column("essential", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("label", sa.String(100), nullable=False),
        sa.CheckConstraint("kind IN ('income', 'expense')", name="ck_cashflow_items_kind"),
        sa.CheckConstraint("amount_vnd > 0", name="ck_cashflow_items_amount"),
        sa.CheckConstraint("recurrence IN ('none', 'monthly')", name="ck_cashflow_items_recurrence"),
    )
    op.create_index("ix_cashflow_items_snapshot", "cashflow_items", ["snapshot_id"])
    op.create_table(
        "goals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("snapshot_id", sa.String(36), sa.ForeignKey("financial_snapshots.id"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("target_vnd", sa.BigInteger(), nullable=False),
        sa.Column("funded_vnd", sa.BigInteger(), nullable=False),
        sa.Column("deadline", sa.Date(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("hard_deadline", sa.Boolean(), nullable=False, server_default="false"),
        sa.CheckConstraint("target_vnd > 0", name="ck_goals_target"),
        sa.CheckConstraint("funded_vnd >= 0 AND funded_vnd <= target_vnd", name="ck_goals_funded"),
        sa.CheckConstraint("priority BETWEEN 1 AND 5", name="ck_goals_priority"),
    )
    op.create_index("ix_goals_snapshot", "goals", ["snapshot_id"])
    op.create_table(
        "scenarios",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        # snapshot_id -> financial_snapshots.id is already enforced by the
        # composite fk_scenarios_snapshot_owner added below.
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("assumptions_json", JSONB(), nullable=False),
        sa.Column("result_json", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["session_id", "snapshot_id"],
            ["financial_snapshots.session_id", "financial_snapshots.id"],
            name="fk_scenarios_snapshot_owner",
        ),
        sa.CheckConstraint("kind IN ('purchase', 'optimization')", name="ck_scenarios_kind"),
    )
    op.create_index("ix_scenarios_session_snapshot", "scenarios", ["session_id", "snapshot_id"])
    op.create_table(
        "drafts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        # base_snapshot_id -> financial_snapshots.id is already enforced by
        # the composite fk_drafts_snapshot_owner added below.
        sa.Column("base_snapshot_id", sa.String(36), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("result_json", JSONB(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("session_id", "id", name="uq_drafts_owner_id"),
        sa.ForeignKeyConstraint(
            ["session_id", "base_snapshot_id"],
            ["financial_snapshots.session_id", "financial_snapshots.id"],
            name="fk_drafts_snapshot_owner",
        ),
        sa.CheckConstraint("kind IN ('profile', 'plan', 'restore')", name="ck_drafts_kind"),
        sa.CheckConstraint("status IN ('pending', 'committed', 'expired')", name="ck_drafts_status"),
    )
    op.create_index("ix_drafts_session_status", "drafts", ["session_id", "status"])
    op.create_table(
        "plans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        # draft_id -> drafts.id is already enforced by the composite
        # fk_plans_draft_owner added below; unique=True is kept (the real
        # one-plan-per-draft invariant), only the plain FK is dropped.
        sa.Column("draft_id", sa.String(36), nullable=False, unique=True),
        # previous_plan_id -> plans.id is already enforced by the composite
        # fk_plans_previous_owner added below (nullable, self-referential).
        sa.Column("previous_plan_id", sa.String(36)),
        sa.Column("result_json", JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("session_id", "id", name="uq_plans_owner_id"),
        sa.ForeignKeyConstraint(
            ["session_id", "draft_id"],
            ["drafts.session_id", "drafts.id"],
            name="fk_plans_draft_owner",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "previous_plan_id"],
            ["plans.session_id", "plans.id"],
            name="fk_plans_previous_owner",
        ),
        sa.CheckConstraint("version >= 1", name="ck_plans_version"),
    )
    op.create_index("ix_plans_session_created", "plans", ["session_id", "created_at"])
    op.create_table(
        "idempotency",
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        # draft_id -> drafts.id is already enforced by the composite
        # fk_idempotency_draft_owner added below.
        sa.Column("draft_id", sa.String(36), nullable=False),
        sa.Column("receipt_json", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("session_id", "request_key", name="pk_idempotency"),
        sa.ForeignKeyConstraint(
            ["session_id", "draft_id"],
            ["drafts.session_id", "drafts.id"],
            name="fk_idempotency_draft_owner",
        ),
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("object_id", sa.String(36)),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("metadata_json", JSONB(), nullable=False),
    )
    op.create_index("ix_audit_events_session_time", "audit_events", ["session_id", "occurred_at"])
    op.create_foreign_key(
        "fk_sessions_current_snapshot_owner",
        "sessions",
        "financial_snapshots",
        ["id", "current_snapshot_id"],
        ["session_id", "id"],
        deferrable=True,
        initially="DEFERRED",
    )


def downgrade() -> None:
    raise RuntimeError("Initial release schema downgrade is intentionally unsupported")
