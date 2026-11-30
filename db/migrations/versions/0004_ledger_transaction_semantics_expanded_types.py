"""Extend ledger_transaction_semantics with narrow, non-account business types.

Additive to 0003: widens the existing `ck_ledger_transaction_semantics_type`
check constraint to also accept `internal_transfer`, `refund`,
`debt_principal_repayment`, and `paid_on_behalf`. No column, row, or
existing value changes -- old rows using `salary_income`/`freelance_income`/
`allowance_income`/`expense` are unaffected. See
`docs/architecture-intelligence-layers.md` ("Grain giao dịch và hợp đồng
canonical") and `docs/api-contract.md` ("Loại giao dịch nội bộ của ledger")
for the business meaning of each new type and what `actual_expense` does
with it.
"""

from alembic import op

revision = "0004_ledger_types"
down_revision = "0003_ledger_semantics"
branch_labels = None
depends_on = None

_OLD_TYPES = "'salary_income', 'freelance_income', 'allowance_income', 'expense'"
_NEW_TYPES = (
    "'salary_income', 'freelance_income', 'allowance_income', 'expense', "
    "'internal_transfer', 'refund', 'debt_principal_repayment', 'paid_on_behalf'"
)


def upgrade() -> None:
    op.drop_constraint(
        "ck_ledger_transaction_semantics_type",
        "ledger_transaction_semantics",
        type_="check",
    )
    op.create_check_constraint(
        "ck_ledger_transaction_semantics_type",
        "ledger_transaction_semantics",
        f"transaction_type IN ({_NEW_TYPES})",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_ledger_transaction_semantics_type",
        "ledger_transaction_semantics",
        type_="check",
    )
    op.create_check_constraint(
        "ck_ledger_transaction_semantics_type",
        "ledger_transaction_semantics",
        f"transaction_type IN ({_OLD_TYPES})",
    )
