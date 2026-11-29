"""Add isolated synthetic demo datasets and their historical ledger."""

import sqlalchemy as sa
from alembic import op

revision = "0002_synthetic_mock_ledger"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "demo_datasets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), nullable=False, unique=True),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("profile_key", sa.String(32), nullable=False),
        sa.Column("seed_version", sa.String(32), nullable=False),
        sa.Column("basis", sa.String(16), nullable=False, server_default="synthetic"),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("history_start", sa.Date(), nullable=False),
        sa.Column("history_end", sa.Date(), nullable=False),
        sa.Column("opening_balance_vnd", sa.BigInteger(), nullable=False),
        sa.Column("transaction_count", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("session_id", "id", name="uq_demo_datasets_owner_id"),
        sa.ForeignKeyConstraint(
            ["session_id", "snapshot_id"],
            ["financial_snapshots.session_id", "financial_snapshots.id"],
            name="fk_demo_datasets_snapshot_owner",
        ),
        sa.CheckConstraint(
            "profile_key IN ('standard', 'steady_salary', 'variable_income', 'tight_budget')",
            name="ck_demo_datasets_profile",
        ),
        sa.CheckConstraint("basis = 'synthetic'", name="ck_demo_datasets_basis"),
        sa.CheckConstraint("history_start <= history_end", name="ck_demo_datasets_history_range"),
        sa.CheckConstraint("history_end < as_of_date", name="ck_demo_datasets_before_as_of"),
        sa.CheckConstraint("opening_balance_vnd >= 0", name="ck_demo_datasets_opening_balance"),
        sa.CheckConstraint("transaction_count >= 0", name="ck_demo_datasets_transaction_count"),
    )
    op.create_table(
        "ledger_transactions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("row_key", sa.String(100), nullable=False),
        sa.Column("transaction_date", sa.Date(), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "dataset_id", "row_key", name="uq_ledger_transactions_dataset_row"
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_ledger_transactions_dataset_owner",
        ),
        sa.CheckConstraint(
            "direction IN ('income', 'expense')", name="ck_ledger_transactions_direction"
        ),
        sa.CheckConstraint("amount_vnd > 0", name="ck_ledger_transactions_amount"),
        sa.CheckConstraint(
            "category IN ('salary', 'freelance', 'allowance', 'housing', 'food', 'utilities', "
            "'transport', 'family_support', 'education', 'lifestyle', 'medical', 'shopping')",
            name="ck_ledger_transactions_category",
        ),
    )
    op.create_index(
        "ix_ledger_transactions_dataset_date",
        "ledger_transactions",
        ["dataset_id", "transaction_date"],
    )
    op.create_index(
        "ix_ledger_transactions_session_date",
        "ledger_transactions",
        ["session_id", "transaction_date"],
    )


def downgrade() -> None:
    op.drop_index("ix_ledger_transactions_session_date", table_name="ledger_transactions")
    op.drop_index("ix_ledger_transactions_dataset_date", table_name="ledger_transactions")
    op.drop_table("ledger_transactions")
    op.drop_table("demo_datasets")
