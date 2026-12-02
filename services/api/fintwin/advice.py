"""Pure funding arithmetic for a purchase or saving goal (rules ``goal_advice_v1``).

Everything is integer VND computed from server figures: the profile snapshot, the profile
context assessment, the ledger's latest-month category totals and the ledger forecast. No
model computes or ranks any of it. The rules are reference heuristics that say what the numbers
imply, not financial advice:

* Monthly capacity is the lower of the three-month average surplus and the forecast next-month
  net. A debt payment that the ledger does not contain is deducted once from *both* figures.
* Capacity is signed. A negative capacity stays negative until a trim has covered it, so a trim
  smaller than the deficit never produces a timeline.
* Cash above the reserve floor counts toward the goal as an estimate only: it is the balance on
  the as-of date, not proof that it can be spent before the next obligation falls due.
* A target term is optional. Without one there is no required monthly amount and no
  feasibility verdict; the term is never defaulted.
* The "trim" scenario only assumes half of the discretionary categories could be cut.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

RULES_VERSION = "goal_advice_v1"
MIN_TARGET_MONTHS = 1
MAX_TARGET_MONTHS = 120
# Categories a person can trim without touching rent, bills, family or health.
DISCRETIONARY_CATEGORIES = ("lifestyle", "shopping")
TRIM_SHARE_NUM, TRIM_SHARE_DEN = 1, 2


def _ceil_div(numerator: int, denominator: int) -> int:
    return -(-numerator // denominator)


def valid_target_months(value: int) -> bool:
    return MIN_TARGET_MONTHS <= value <= MAX_TARGET_MONTHS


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


def _months_to_cover(need: int, per_month: int) -> int | None:
    """Whole months to cover ``need``; ``0`` when nothing is needed, ``None`` when it never is."""
    if need == 0:
        return 0
    return _ceil_div(need, per_month) if per_month > 0 else None


def goal_funding_brief(data: GoalAdviceInput) -> dict[str, Any]:
    """Capacity, timelines and a trim scenario for funding ``goal_vnd``."""
    if data.goal_vnd <= 0:
        raise ValueError("goal_vnd must be positive")
    target = data.target_months
    if target is not None and not valid_target_months(target):
        raise ValueError("target_months out of range")

    debt = data.unrecorded_debt_payment_vnd
    surplus = data.income_basis_vnd - data.expense_basis_vnd - debt
    forecast_net = None if data.forecast_net_vnd is None else data.forecast_net_vnd - debt
    capacity = surplus if forecast_net is None else min(surplus, forecast_net)
    usable = max(capacity, 0)

    free_cash = max(data.balance_vnd - data.reserve_vnd, 0)
    need_more = max(data.goal_vnd - free_cash, 0)
    months_at_capacity = _months_to_cover(need_more, usable)

    reserve_and_goal = max(data.reserve_gap_vnd + data.goal_vnd - free_cash, 0)
    months_reserve_and_goal = _months_to_cover(reserve_and_goal, usable)

    spend = data.category_spend_vnd or {}
    discretionary = {code: spend[code] for code in DISCRETIONARY_CATEGORIES if spend.get(code, 0) > 0}
    trim_per_month = sum(discretionary.values()) * TRIM_SHARE_NUM // TRIM_SHARE_DEN
    # The trim first pays off a deficit; only what is left over is new capacity.
    trimmed_capacity = max(0, capacity + trim_per_month)
    months_with_trim = _months_to_cover(need_more, trimmed_capacity)

    required_per_month: int | None = None
    gap_per_month: int | None = None
    target_feasible: bool | None = None
    trim_closes_gap: bool | None = None
    if target is not None:
        required_per_month = _ceil_div(need_more, target)
        gap_per_month = max(required_per_month - usable, 0)
        target_feasible = gap_per_month == 0
        trim_closes_gap = trimmed_capacity >= required_per_month

    return {
        "rules_version": RULES_VERSION,
        "goal_vnd": data.goal_vnd,
        "target_months": target,
        "surplus_basis_vnd": surplus,
        "forecast_net_vnd": forecast_net,
        "unrecorded_debt_payment_vnd": debt,
        "monthly_capacity_vnd": capacity,
        "free_cash_vnd": free_cash,
        "need_more_vnd": need_more,
        "months_at_capacity": months_at_capacity,
        "required_per_month_vnd": required_per_month,
        "gap_per_month_vnd": gap_per_month,
        "target_feasible": target_feasible,
        "reserve_gap_vnd": data.reserve_gap_vnd,
        "reserve_and_goal_vnd": reserve_and_goal,
        "months_reserve_and_goal": months_reserve_and_goal,
        "discretionary": discretionary,
        "trim_per_month_vnd": trim_per_month,
        "capacity_with_trim_vnd": trimmed_capacity,
        "months_with_trim": months_with_trim,
        "trim_closes_gap": trim_closes_gap,
    }
