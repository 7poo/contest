"""Add confirmed structured ledger reconciliation overlays."""

import sqlalchemy as sa
from alembic import op

revision = "0009_structured_reconciliation"
down_revision = "0008_structured_bill_split"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ledger_reconciliation_drafts",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("base_snapshot_id", sa.String(36), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("transaction_date", sa.Date(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_ledger_reconciliation_drafts_dataset_owner",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "base_snapshot_id"],
            ["financial_snapshots.session_id", "financial_snapshots.id"],
            name="fk_ledger_reconciliation_drafts_snapshot_owner",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ledger_reconciliation_drafts"),
        sa.UniqueConstraint(
            "session_id", "id", name="uq_ledger_reconciliation_drafts_owner_id"
        ),
        sa.CheckConstraint(
            "base_version >= 1", name="ck_ledger_reconciliation_drafts_base_version"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'committed', 'expired')",
            name="ck_ledger_reconciliation_drafts_status",
        ),
    )
    op.create_table(
        "ledger_reconciliation_idempotency",
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("reconciliation_draft_id", sa.String(36), nullable=False),
        sa.Column("receipt_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id", "reconciliation_draft_id"],
            ["ledger_reconciliation_drafts.session_id", "ledger_reconciliation_drafts.id"],
            name="fk_ledger_reconciliation_idempotency_draft_owner",
        ),
        sa.PrimaryKeyConstraint(
            "session_id", "request_key", name="pk_ledger_reconciliation_idempotency"
        ),
    )
    op.create_table(
        "ledger_reconciliation_entries",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("reconciliation_draft_id", sa.String(36), nullable=False),
        sa.Column("entry_id", sa.String(36), nullable=False),
        sa.Column("transaction_date", sa.Date(), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_ledger_reconciliation_entries_dataset_owner",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "reconciliation_draft_id"],
            ["ledger_reconciliation_drafts.session_id", "ledger_reconciliation_drafts.id"],
            name="fk_ledger_reconciliation_entries_draft_owner",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ledger_reconciliation_entries"),
        sa.UniqueConstraint(
            "session_id", "dataset_id", "entry_id",
            name="uq_ledger_reconciliation_entries_scope_entry",
        ),
        sa.CheckConstraint(
            "direction IN ('income', 'expense')",
            name="ck_ledger_reconciliation_entries_direction",
        ),
        sa.CheckConstraint("amount_vnd > 0", name="ck_ledger_reconciliation_entries_amount"),
        sa.CheckConstraint(
            "(direction = 'income' AND category IN ('salary', 'freelance', 'allowance')) OR "
            "(direction = 'expense' AND category IN ('housing', 'food', 'utilities', 'transport', "
            "'family_support', 'education', 'lifestyle', 'medical', 'shopping'))",
            name="ck_ledger_reconciliation_entries_category_direction",
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    for table_name in (
        "ledger_reconciliation_entries",
        "ledger_reconciliation_idempotency",
        "ledger_reconciliation_drafts",
    ):
        if bind.execute(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")).first() is not None:
            raise RuntimeError("cannot downgrade while structured reconciliation records exist")
    op.drop_table("ledger_reconciliation_entries")
    op.drop_table("ledger_reconciliation_idempotency")
    op.drop_table("ledger_reconciliation_drafts")
