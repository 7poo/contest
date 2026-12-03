"""What-if on monthly averages: change a category, add a monthly amount, see the new surplus.

Pure integer-VND arithmetic with no database or model access. The caller passes the monthly
averages read from the ledger; every figure here is computed in this module, never by a model.
Percentages are basis points (100 bp = 1%) and every division rounds half up, explicitly.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

MAX_ADJUSTMENTS = 5
MAX_CHANGE_BP = 10_000
MAX_MONTHS_TO_TARGET = 1_200  # 100 years: beyond this the answer is "practically never"


@dataclass(frozen=True)
class CategoryChange:
    """Raise (positive) or cut (negative) the monthly spending of one category."""

    category: str
    change_bp: int


@dataclass(frozen=True)
class MonthlyAmount:
    """A new recurring monthly amount of income or expense."""

    direction: Literal["income", "expense"]
    amount_vnd: int


@dataclass(frozen=True)
class IncomeChange:
    """Raise or cut the monthly income by a share of itself."""

    change_bp: int


Adjustment = CategoryChange | MonthlyAmount | IncomeChange


@dataclass(frozen=True)
class ScenarioResult:
    income_before_vnd: int
    expense_before_vnd: int
    surplus_before_vnd: int
    income_after_vnd: int
    expense_after_vnd: int
    surplus_after_vnd: int
    months_to_target_before: int | None
    months_to_target_after: int | None
    target_vnd: int | None


def round_half_up_div(numerator: int, denominator: int) -> int:
    """Integer division rounding half away from zero; ``denominator`` must be positive."""
    if denominator <= 0:
        raise ValueError("denominator must be positive")
    quotient, remainder = divmod(abs(numerator), denominator)
    if remainder * 2 >= denominator:
        quotient += 1
    return quotient if numerator >= 0 else -quotient


def apply_bp(amount_vnd: int, change_bp: int) -> int:
    """``amount`` changed by ``change_bp`` basis points, rounded half up."""
    return round_half_up_div(amount_vnd * (10_000 + change_bp), 10_000)


def months_to_reach(target_vnd: int, starting_vnd: int, monthly_surplus_vnd: int) -> int | None:
    """Whole months of saving ``monthly_surplus`` to go from ``starting`` to ``target``.

    ``0`` when the target is already met; ``None`` when the surplus is not positive.
    """
    need = target_vnd - starting_vnd
    if need <= 0:
        return 0
    if monthly_surplus_vnd <= 0:
        return None
    return -(-need // monthly_surplus_vnd)


def simulate_scenario(
    *,
    monthly_income_vnd: int,
    monthly_expense_vnd: int,
    category_expense_vnd: Mapping[str, int],
    adjustments: Sequence[Adjustment],
    target_amount_vnd: int | None = None,
    starting_amount_vnd: int = 0,
) -> ScenarioResult:
    """Apply ``adjustments`` to the monthly averages and report before and after.

    ``category_expense_vnd`` holds the per-category monthly average; the total expense is passed
    separately so ``expense_before`` equals the ledger's own average even when category averages
    carry rounding. A category change moves total expense by exactly the change of its own
    amount. At most one change per category and one income change are allowed.
    """
    if not adjustments or len(adjustments) > MAX_ADJUSTMENTS:
        raise ValueError("adjustments must hold between 1 and 5 items")
    if monthly_income_vnd < 0 or monthly_expense_vnd < 0 or starting_amount_vnd < 0:
        raise ValueError("amounts must not be negative")
    if target_amount_vnd is not None and target_amount_vnd <= 0:
        raise ValueError("target amount must be positive")

    income_change_bp = 0
    income_changes = 0
    extra_income = 0
    expense_delta = 0
    seen_categories: set[str] = set()
    for item in adjustments:
        if isinstance(item, CategoryChange):
            if not -MAX_CHANGE_BP <= item.change_bp <= MAX_CHANGE_BP:
                raise ValueError("change_bp must be within -10000..10000")
            if item.category in seen_categories:
                raise ValueError("duplicate category adjustment")
            seen_categories.add(item.category)
            base = category_expense_vnd.get(item.category)
            if base is None:
                raise ValueError("unknown category")
            expense_delta += apply_bp(base, item.change_bp) - base
        elif isinstance(item, IncomeChange):
            if not -MAX_CHANGE_BP <= item.change_bp <= MAX_CHANGE_BP:
                raise ValueError("change_bp must be within -10000..10000")
            income_changes += 1
            if income_changes > 1:
                raise ValueError("only one income change is allowed")
            income_change_bp = item.change_bp
        elif isinstance(item, MonthlyAmount):
            if item.amount_vnd <= 0:
                raise ValueError("monthly amount must be positive")
            if item.direction == "income":
                extra_income += item.amount_vnd
            else:
                expense_delta += item.amount_vnd
        else:  # pragma: no cover - the union is closed
            raise TypeError("unsupported adjustment")

    income_after = apply_bp(monthly_income_vnd, income_change_bp) + extra_income
    expense_after = monthly_expense_vnd + expense_delta
    surplus_before = monthly_income_vnd - monthly_expense_vnd
    surplus_after = income_after - expense_after

    before: int | None = None
    after: int | None = None
    if target_amount_vnd is not None:
        before = months_to_reach(target_amount_vnd, starting_amount_vnd, surplus_before)
        after = months_to_reach(target_amount_vnd, starting_amount_vnd, surplus_after)
        if before is not None and before > MAX_MONTHS_TO_TARGET:
            before = None
        if after is not None and after > MAX_MONTHS_TO_TARGET:
            after = None
    return ScenarioResult(
        income_before_vnd=monthly_income_vnd,
        expense_before_vnd=monthly_expense_vnd,
        surplus_before_vnd=surplus_before,
        income_after_vnd=income_after,
        expense_after_vnd=expense_after,
        surplus_after_vnd=surplus_after,
        months_to_target_before=before,
        months_to_target_after=after,
        target_vnd=target_amount_vnd,
    )
