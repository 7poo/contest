"""Shared integer-VND definitions for ledger income and personal expense.

Keep these row-level rules in one place so scalar semantic metrics, grouped
metrics, savings rate, and forecast targets cannot drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from ..seed import infer_legacy_transaction_type

RECOGNIZED_INCOME_TYPES = frozenset(
    {"salary_income", "freelance_income", "allowance_income"}
)


@dataclass(frozen=True)
class LedgerMetricRow:
    """Minimal canonical row shared by seed and confirmed reconciliation data."""

    transaction_date: date
    direction: str
    amount_vnd: int
    category: str
    transaction_type: str
    bill_receivable_vnd: int | None = None


def reconciliation_metric_row(
    *,
    transaction_date: date,
    direction: str,
    amount_vnd: int,
    category: str,
) -> LedgerMetricRow:
    """Convert a validated committed overlay row into the shared metric shape."""
    transaction_type = infer_legacy_transaction_type(direction, category)
    return LedgerMetricRow(
        transaction_date=transaction_date,
        direction=direction,
        amount_vnd=int(amount_vnd),
        category=category,
        transaction_type=transaction_type,
    )


def recognized_income_contribution(transaction_type: str, amount_vnd: int) -> int:
    """Return recognized income in integer VND for one ledger row."""
    if transaction_type in RECOGNIZED_INCOME_TYPES:
        return int(amount_vnd)
    return 0


def gross_cash_outflow_contribution(
    direction: str,
    transaction_type: str,
    amount_vnd: int,
) -> int:
    """Return gross external cash outflow; refunds never rewrite prior outflow."""
    if direction == "expense" and transaction_type != "internal_transfer":
        return int(amount_vnd)
    return 0


def personal_expense_contribution(
    transaction_type: str,
    amount_vnd: int,
    *,
    bill_receivable_vnd: int | None = None,
) -> int:
    """Return one row's contribution to net personal consumption expense.

    A confirmed bill split reduces only the original expense's personal
    share. Refunds are assigned to their recorded period/category and may
    produce a negative contribution. Other cash movements do not count as
    consumption expense.
    """
    amount = int(amount_vnd)
    if transaction_type == "expense":
        return amount - int(bill_receivable_vnd or 0)
    if transaction_type == "refund":
        return -amount
    return 0


def transaction_contribution(
    transaction_type: str,
    amount_vnd: int,
    *,
    bill_receivable_vnd: int | None = None,
) -> tuple[int, int]:
    """Return ``(recognized_income_vnd, personal_expense_vnd)`` for a row."""
    return (
        recognized_income_contribution(transaction_type, amount_vnd),
        personal_expense_contribution(
            transaction_type,
            amount_vnd,
            bill_receivable_vnd=bill_receivable_vnd,
        ),
    )


