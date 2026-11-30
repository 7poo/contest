"""Add canonical business type sidecar for synthetic ledger rows."""

import sqlalchemy as sa
from alembic import op

revision = "0003_ledger_semantics"
down_revision = "0002_synthetic_mock_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ledger_transaction_semantics",
        sa.Column(
            "transaction_id",
            sa.String(36),
            sa.ForeignKey("ledger_transactions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("transaction_type", sa.String(32), nullable=False),
        sa.CheckConstraint(
            "transaction_type IN ('salary_income', 'freelance_income', "
            "'allowance_income', 'expense')",
            name="ck_ledger_transaction_semantics_type",
        ),
    )


def downgrade() -> None:
    op.drop_table("ledger_transaction_semantics")
