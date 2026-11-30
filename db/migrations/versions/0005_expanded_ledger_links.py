"""Add scoped transfer, refund, account, and receivable sidecars.

All new relations are additive. Existing ledger rows and the source table are
left untouched so SQLite volumes created by `metadata.create_all()` remain
readable; the application adds these missing tables on startup. PostgreSQL
installs the same tables through Alembic.
"""

import sqlalchemy as sa
from alembic import op

revision = "0005_ledger_links"
down_revision = "0004_ledger_types"
branch_labels = None
depends_on = None


_EXTENDED_TRANSACTION_TYPES = (
    "'internal_transfer', 'refund', 'debt_principal_repayment', "
    "'paid_on_behalf', 'receivable'"
)


def upgrade() -> None:
    op.create_table(
        "ledger_extended_transaction_semantics",
        sa.Column(
            "transaction_id",
            sa.String(36),
            sa.ForeignKey("ledger_transactions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("transaction_type", sa.String(32), nullable=False),
        sa.CheckConstraint(
            f"transaction_type IN ({_EXTENDED_TRANSACTION_TYPES})",
            name="ck_ledger_extended_transaction_semantics_type",
        ),
    )

    op.create_table(
        "ledger_accounts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("account_key", sa.String(32), nullable=False),
        sa.Column("opening_balance_vnd", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_ledger_accounts_dataset_owner",
        ),
        sa.UniqueConstraint("session_id", "dataset_id", "id", name="uq_ledger_accounts_scope_id"),
        sa.UniqueConstraint(
            "session_id", "dataset_id", "account_key", name="uq_ledger_accounts_scope_key"
        ),
        sa.CheckConstraint("length(account_key) BETWEEN 1 AND 32", name="ck_ledger_accounts_key"),
        sa.CheckConstraint("opening_balance_vnd >= 0", name="ck_ledger_accounts_opening_balance"),
    )

    op.create_table(
        "ledger_transaction_accounts",
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("dataset_id", sa.String(36), primary_key=True),
        sa.Column("account_id", sa.String(36), nullable=False),
        sa.Column("row_key", sa.String(100), primary_key=True),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_ledger_transaction_accounts_dataset_owner",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "row_key"],
            ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
            name="fk_ledger_transaction_accounts_source_row",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id", "account_id"],
            ["ledger_accounts.session_id", "ledger_accounts.dataset_id", "ledger_accounts.id"],
            name="fk_ledger_transaction_accounts_account_owner",
        ),
    )

    op.create_table(
        "ledger_transfer_pairs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("transfer_code", sa.String(64), nullable=False),
        sa.Column("outgoing_row_key", sa.String(100), nullable=False),
        sa.Column("incoming_row_key", sa.String(100), nullable=False),
        sa.Column("source_account_id", sa.String(36), nullable=False),
        sa.Column("destination_account_id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_ledger_transfer_pairs_dataset_owner",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "outgoing_row_key"],
            ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
            name="fk_ledger_transfer_pairs_outgoing_source_row",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "incoming_row_key"],
            ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
            name="fk_ledger_transfer_pairs_incoming_source_row",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id", "source_account_id"],
            ["ledger_accounts.session_id", "ledger_accounts.dataset_id", "ledger_accounts.id"],
            name="fk_ledger_transfer_pairs_source_account_owner",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id", "destination_account_id"],
            ["ledger_accounts.session_id", "ledger_accounts.dataset_id", "ledger_accounts.id"],
            name="fk_ledger_transfer_pairs_destination_account_owner",
        ),
        sa.UniqueConstraint("session_id", "transfer_code", name="uq_ledger_transfer_pairs_session_code"),
        sa.UniqueConstraint(
            "session_id", "dataset_id", "outgoing_row_key", name="uq_ledger_transfer_pairs_outgoing"
        ),
        sa.UniqueConstraint(
            "session_id", "dataset_id", "incoming_row_key", name="uq_ledger_transfer_pairs_incoming"
        ),
        sa.CheckConstraint("length(transfer_code) BETWEEN 1 AND 64", name="ck_ledger_transfer_pairs_code"),
        sa.CheckConstraint(
            "outgoing_row_key <> incoming_row_key",
            name="ck_ledger_transfer_pairs_distinct_transactions",
        ),
        sa.CheckConstraint(
            "source_account_id <> destination_account_id",
            name="ck_ledger_transfer_pairs_distinct_accounts",
        ),
    )

    op.create_table(
        "ledger_receivables",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("paid_on_behalf_row_key", sa.String(100), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["dataset_id", "paid_on_behalf_row_key"],
            ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
            name="fk_ledger_receivables_origin_source_row",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_ledger_receivables_dataset_owner",
        ),
        sa.UniqueConstraint("session_id", "dataset_id", "id", name="uq_ledger_receivables_scope_id"),
        sa.UniqueConstraint(
            "session_id", "dataset_id", "paid_on_behalf_row_key",
            name="uq_ledger_receivables_origin",
        ),
        sa.CheckConstraint("amount_vnd > 0", name="ck_ledger_receivables_amount"),
    )

    op.create_table(
        "ledger_receivable_collections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("receivable_id", sa.String(36), nullable=False),
        sa.Column("row_key", sa.String(100), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_ledger_receivable_collections_dataset_owner",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "row_key"],
            ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
            name="fk_ledger_receivable_collections_source_row",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id", "receivable_id"],
            ["ledger_receivables.session_id", "ledger_receivables.dataset_id", "ledger_receivables.id"],
            name="fk_ledger_receivable_collections_receivable_owner",
        ),
        sa.UniqueConstraint(
            "session_id", "dataset_id", "row_key",
            name="uq_ledger_receivable_collections_transaction",
        ),
        sa.CheckConstraint("amount_vnd > 0", name="ck_ledger_receivable_collections_amount"),
    )

    op.create_table(
        "ledger_refund_links",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("original_row_key", sa.String(100), nullable=False),
        sa.Column("refund_row_key", sa.String(100), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["dataset_id", "original_row_key"],
            ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
            name="fk_ledger_refund_links_original_source_row",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "refund_row_key"],
            ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
            name="fk_ledger_refund_links_refund_source_row",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_ledger_refund_links_dataset_owner",
        ),
        sa.UniqueConstraint(
            "session_id", "dataset_id", "refund_row_key",
            name="uq_ledger_refund_links_refund_transaction",
        ),
        sa.CheckConstraint("amount_vnd > 0", name="ck_ledger_refund_links_amount"),
        sa.CheckConstraint(
            "original_row_key <> refund_row_key",
            name="ck_ledger_refund_links_distinct_transactions",
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    populated_tables = (
        "ledger_extended_transaction_semantics",
        "ledger_accounts",
        "ledger_transaction_accounts",
        "ledger_transfer_pairs",
        "ledger_receivables",
        "ledger_receivable_collections",
        "ledger_refund_links",
    )
    for table_name in populated_tables:
        if bind.execute(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")).first() is not None:
            raise RuntimeError(
                "cannot downgrade ledger links while expanded ledger rows exist"
            )
    op.drop_table("ledger_refund_links")
    op.drop_table("ledger_receivable_collections")
    op.drop_table("ledger_receivables")
    op.drop_table("ledger_transfer_pairs")
    op.drop_table("ledger_transaction_accounts")
    op.drop_table("ledger_accounts")
    op.drop_table("ledger_extended_transaction_semantics")
