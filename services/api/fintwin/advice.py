"""Pure funding arithmetic for a purchase or saving goal (rules ``goal_advice_v1``).

Everything is integer VND computed from server figures: the profile snapshot, the profile
context assessment, the ledger's latest-month category totals and the ledger forecast. No
model computes or ranks any of it. The rules are reference heuristics that say what the numbers
imply, not financial advice: monthly capacity is the lower of the three-month average surplus and
the forecast next-month net, cash above the reserve floor counts toward the goal, and the
"trim" scenario only assumes half of the discretionary categories could be cut.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

RULES_VERSION = "goal_advice_v1"
DEFAULT_TARGET_MONTHS = 12
MIN_TARGET_MONTHS = 1
MAX_TARGET_MONTHS = 120
# Categories a person can trim without touching rent, bills, family or health.
DISCRETIONARY_CATEGORIES = ("lifestyle", "shopping")
TRIM_SHARE_NUM, TRIM_SHARE_DEN = 1, 2


def _ceil_div(numerator: int, denominator: int) -> int:
    return -(-numerator // denominator)


@dataclass(frozen=True)
class GoalAdviceInput:
    goal_vnd: int
    target_months: int | None
    balance_vnd: int
    reserve_vnd: int
    income_basis_vnd: int
    expense_basis_vnd: int
    unrecorded_debt_payment_vnd: int
    reserve_gap_vnd: int
    forecast_net_vnd: int | None
    category_spend_vnd: dict[str, int] | None


def goal_funding_brief(data: GoalAdviceInput) -> dict[str, Any]:
    """Capacity, timelines and a trim scenario for funding ``goal_vnd``."""
    if data.goal_vnd <= 0:
        raise ValueError("goal_vnd must be positive")
    target = DEFAULT_TARGET_MONTHS if data.target_months is None else data.target_months
    if not MIN_TARGET_MONTHS <= target <= MAX_TARGET_MONTHS:
        raise ValueError("target_months out of range")

    surplus = data.income_basis_vnd - data.expense_basis_vnd - data.unrecorded_debt_payment_vnd
    capacity = surplus if data.forecast_net_vnd is None else min(surplus, data.forecast_net_vnd)
    usable = max(capacity, 0)

    free_cash = max(data.balance_vnd - data.reserve_vnd, 0)
    need_more = max(data.goal_vnd - free_cash, 0)
    months_at_capacity = _ceil_div(need_more, usable) if need_more > 0 and usable > 0 else (0 if need_more == 0 else None)

    required_per_month = _ceil_div(need_more, target)
    gap_per_month = max(required_per_month - usable, 0)

    reserve_and_goal = max(data.reserve_gap_vnd + data.goal_vnd - free_cash, 0)
    months_reserve_and_goal = (
        _ceil_div(reserve_and_goal, usable) if reserve_and_goal > 0 and usable > 0 else (0 if reserve_and_goal == 0 else None)
    )

    spend = data.category_spend_vnd or {}
    discretionary = {code: spend[code] for code in DISCRETIONARY_CATEGORIES if spend.get(code, 0) > 0}
    pool = sum(discretionary.values())
    trim_per_month = pool * TRIM_SHARE_NUM // TRIM_SHARE_DEN
    trimmed_capacity = usable + trim_per_month
    months_with_trim = (
        _ceil_div(need_more, trimmed_capacity) if need_more > 0 and trimmed_capacity > 0 else (0 if need_more == 0 else None)
    )

    return {
        "rules_version": RULES_VERSION,
        "goal_vnd": data.goal_vnd,
        "target_months": target,
        "surplus_basis_vnd": surplus,
        "forecast_net_vnd": data.forecast_net_vnd,
        "monthly_capacity_vnd": capacity,
        "free_cash_vnd": free_cash,
        "need_more_vnd": need_more,
        "months_at_capacity": months_at_capacity,
        "required_per_month_vnd": required_per_month,
        "gap_per_month_vnd": gap_per_month,
        "target_feasible": gap_per_month == 0,
        "reserve_gap_vnd": data.reserve_gap_vnd,
        "reserve_and_goal_vnd": reserve_and_goal,
        "months_reserve_and_goal": months_reserve_and_goal,
        "discretionary": discretionary,
        "trim_per_month_vnd": trim_per_month,
        "capacity_with_trim_vnd": trimmed_capacity,
        "months_with_trim": months_with_trim,
        "trim_closes_gap": trim_per_month >= gap_per_month,
    }
