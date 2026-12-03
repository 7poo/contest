"""Cash-flow stability from per-month income and expense totals.

Pure integer-VND arithmetic with no database or model access. The caller passes the
months the ledger actually has; the verdict is a reference heuristic with named
thresholds, not financial advice. A model may phrase the result but never computes it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

HEURISTICS_VERSION = "cashflow_stability_v1"
MIN_MONTHS = 2
# A swing between the highest and the lowest month, as basis points of the monthly average.
STABLE_SWING_BP = 1_500
UNEVEN_SWING_BP = 3_500
# Spending as a share of income: below the first value is comfortable, from the second it exceeds income.
COMFORTABLE_EXPENSE_SHARE_BP = 7_000
OVERSPENDING_EXPENSE_SHARE_BP = 10_000


def _half_up_div(numerator: int, denominator: int) -> int:
    quotient, remainder = divmod(abs(numerator), denominator)
    if remainder * 2 >= denominator:
        quotient += 1
    return quotient if numerator >= 0 else -quotient


def _swing_bp(values: Sequence[int]) -> int | None:
    average = sum(values) // len(values)
    if average <= 0:
        return None
    return (max(values) - min(values)) * 10_000 // average


def cashflow_stability(months: Sequence[tuple[str, int, int]]) -> dict[str, Any]:
    """Summarize ``(month_key, income_vnd, expense_vnd)`` rows, oldest first.

    ``verdict`` is one of ``insufficient_data``, ``shortfall`` (some month spent more than it
    earned), ``uneven`` (income or spending swings a lot), ``fairly_steady`` or ``steady``.
    """
    rows = [
        {"month": key, "income_vnd": income, "expense_vnd": expense, "net_vnd": income - expense}
        for key, income, expense in months
    ]
    base: dict[str, Any] = {
        "heuristics_version": HEURISTICS_VERSION,
        "months": rows,
        "months_count": len(rows),
    }
    if len(rows) < MIN_MONTHS:
        return {**base, "verdict": "insufficient_data"}

    count = len(rows)
    incomes = [row["income_vnd"] for row in rows]
    expenses = [row["expense_vnd"] for row in rows]
    nets = [row["net_vnd"] for row in rows]
    shortfall_months = [row for row in rows if row["net_vnd"] < 0]
    income_swing_bp = _swing_bp(incomes)
    expense_swing_bp = _swing_bp(expenses)
    worst = min(rows, key=lambda row: row["net_vnd"])

    swings = [bp for bp in (income_swing_bp, expense_swing_bp) if bp is not None]
    widest = max(swings) if swings else 0
    if shortfall_months:
        verdict = "shortfall"
    elif widest >= UNEVEN_SWING_BP:
        verdict = "uneven"
    elif widest >= STABLE_SWING_BP:
        verdict = "fairly_steady"
    else:
        verdict = "steady"

    avg_income = _half_up_div(sum(incomes), count)
    avg_expense = _half_up_div(sum(expenses), count)
    expense_share_bp = avg_expense * 10_000 // avg_income if avg_income > 0 else None
    if expense_share_bp is None or expense_share_bp >= OVERSPENDING_EXPENSE_SHARE_BP:
        spending_level = "overspending"
    elif expense_share_bp >= COMFORTABLE_EXPENSE_SHARE_BP:
        spending_level = "tight"
    else:
        spending_level = "comfortable"

    return {
        **base,
        "verdict": verdict,
        "avg_income_vnd": avg_income,
        "avg_expense_vnd": avg_expense,
        "avg_net_vnd": _half_up_div(sum(nets), count),
        "expense_share_bp": expense_share_bp,
        "saving_share_bp": None if expense_share_bp is None else max(10_000 - expense_share_bp, 0),
        "spending_level": spending_level,
        "shortfall_months": len(shortfall_months),
        "worst_month": worst["month"],
        "worst_net_vnd": worst["net_vnd"],
        "income_swing_vnd": max(incomes) - min(incomes),
        "expense_swing_vnd": max(expenses) - min(expenses),
        "income_swing_bp": income_swing_bp,
        "expense_swing_bp": expense_swing_bp,
    }
