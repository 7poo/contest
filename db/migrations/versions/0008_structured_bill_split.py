"""Add session-scoped structured bill drafts and ledger allocation sidecar."""

import sqlalchemy as sa
from alembic import op

revision = "0008_structured_bill_split"
down_revision = "0007_agent_workflows"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bill_split_drafts",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("source_row_key", sa.String(100), nullable=False),
        sa.Column("base_snapshot_id", sa.String(36), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_bill_split_drafts_dataset_owner",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "base_snapshot_id"],
            ["financial_snapshots.session_id", "financial_snapshots.id"],
            name="fk_bill_split_drafts_snapshot_owner",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "source_row_key"],
            ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
            name="fk_bill_split_drafts_source_row",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_bill_split_drafts"),
        sa.UniqueConstraint("session_id", "id", name="uq_bill_split_drafts_owner_id"),
        sa.CheckConstraint("base_version >= 1", name="ck_bill_split_drafts_base_version"),
        sa.CheckConstraint(
            "status IN ('pending', 'committed', 'expired')",
            name="ck_bill_split_drafts_status",
        ),
    )
    op.create_table(
        "bill_split_idempotency",
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("bill_draft_id", sa.String(36), nullable=False),
        sa.Column("receipt_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id", "bill_draft_id"],
            ["bill_split_drafts.session_id", "bill_split_drafts.id"],
            name="fk_bill_split_idempotency_draft_owner",
        ),
        sa.PrimaryKeyConstraint("session_id", "request_key", name="pk_bill_split_idempotency"),
    )
    op.create_table(
        "ledger_bill_splits",
        sa.Column("bill_draft_id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("source_row_key", sa.String(100), nullable=False),
        sa.Column("receivable_id", sa.String(36), nullable=False),
        sa.Column("total_vnd", sa.BigInteger(), nullable=False),
        sa.Column("payer_share_vnd", sa.BigInteger(), nullable=False),
        sa.Column("receivable_vnd", sa.BigInteger(), nullable=False),
        sa.Column("allocations_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_ledger_bill_splits_dataset_owner",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "bill_draft_id"],
            ["bill_split_drafts.session_id", "bill_split_drafts.id"],
            name="fk_ledger_bill_splits_draft_owner",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "source_row_key"],
            ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
            name="fk_ledger_bill_splits_source_row",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id", "receivable_id"],
            ["ledger_receivables.session_id", "ledger_receivables.dataset_id", "ledger_receivables.id"],
            name="fk_ledger_bill_splits_receivable_owner",
        ),
        sa.PrimaryKeyConstraint("bill_draft_id", name="pk_ledger_bill_splits"),
        sa.UniqueConstraint(
            "session_id", "dataset_id", "source_row_key", name="uq_ledger_bill_splits_source"
        ),
        sa.UniqueConstraint(
            "session_id", "dataset_id", "receivable_id", name="uq_ledger_bill_splits_receivable"
        ),
        sa.CheckConstraint("total_vnd > 0", name="ck_ledger_bill_splits_total"),
        sa.CheckConstraint(
            "payer_share_vnd >= 0 AND receivable_vnd > 0 "
            "AND total_vnd = payer_share_vnd + receivable_vnd",
            name="ck_ledger_bill_splits_reconciliation",
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    for table_name in ("ledger_bill_splits", "bill_split_idempotency", "bill_split_drafts"):
        if bind.execute(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")).first() is not None:
            raise RuntimeError("cannot downgrade structured bill split while bill records exist")
    op.drop_table("ledger_bill_splits")
    op.drop_table("bill_split_idempotency")
    op.drop_table("bill_split_drafts")
