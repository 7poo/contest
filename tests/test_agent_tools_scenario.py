"""Scenario math: integer VND, explicit half-up rounding, basis-point changes, hand-computed."""

from __future__ import annotations

import pytest
from fintwin.scenario import (
    CategoryChange,
    IncomeChange,
    MonthlyAmount,
    apply_bp,
    months_to_reach,
    round_half_up_div,
    simulate_scenario,
)

BASE = {"monthly_income_vnd": 20_000_000, "monthly_expense_vnd": 18_000_000}
CATEGORIES = {"food": 3_500_000, "lifestyle": 4_500_000}


def _run(adjustments, **extra):
    return simulate_scenario(**BASE, category_expense_vnd=CATEGORIES, adjustments=adjustments, **extra)


def test_half_up_rounding_is_explicit_not_bankers():
    assert round_half_up_div(5, 2) == 3 and round_half_up_div(7, 2) == 4 and round_half_up_div(-5, 2) == -3
    assert apply_bp(1_005, -5_000) == 503  # 502.5 rounds up, not to the even 502
    assert apply_bp(5, 1_000) == 6  # 5.5
    assert apply_bp(999, -3_333) == 666  # 666.0 exactly stays
    assert apply_bp(10, 10_000) == 20 and apply_bp(10, -10_000) == 0


def test_category_cut_moves_total_expense_by_that_categorys_change():
    result = _run([CategoryChange("food", -2_000)])
    assert result.expense_before_vnd == 18_000_000
    assert result.expense_after_vnd == 18_000_000 - 700_000
    assert (result.surplus_before_vnd, result.surplus_after_vnd) == (2_000_000, 2_700_000)


def test_rounding_inside_a_category_change():
    result = simulate_scenario(
        monthly_income_vnd=1_000,
        monthly_expense_vnd=900,
        category_expense_vnd={"food": 333},
        adjustments=[CategoryChange("food", -1_500)],  # 333 * 0.85 = 283.05 -> 283
    )
    assert result.expense_after_vnd == 900 - (333 - 283)


def test_income_change_and_extra_monthly_amounts():
    result = _run(
        [
            IncomeChange(500),  # +5% of 20.000.000
            MonthlyAmount("income", 300_000),
            MonthlyAmount("expense", 1_000_000),
        ]
    )
    assert result.income_after_vnd == 21_000_000 + 300_000
    assert result.expense_after_vnd == 19_000_000
    assert result.surplus_after_vnd == 2_300_000


def test_months_to_target_use_ceiling_and_starting_amount():
    result = _run([CategoryChange("lifestyle", -5_000)], target_amount_vnd=25_000_000, starting_amount_vnd=5_000_000)
    # before: ceil(20M / 2M) = 10; after: surplus 2M + 2.25M = 4.25M, ceil(20M / 4.25M) = 5
    assert (result.months_to_target_before, result.months_to_target_after) == (10, 5)
    already = _run([IncomeChange(100)], target_amount_vnd=1_000_000, starting_amount_vnd=1_000_000)
    assert already.months_to_target_after == 0


def test_non_positive_surplus_never_reaches_the_target():
    result = _run([MonthlyAmount("expense", 2_000_000)], target_amount_vnd=10_000_000)
    assert result.surplus_after_vnd == 0 and result.months_to_target_after is None
    assert result.months_to_target_before == 5
    deficit = _run([MonthlyAmount("expense", 3_000_000)], target_amount_vnd=10_000_000)
    assert deficit.surplus_after_vnd == -1_000_000 and deficit.months_to_target_after is None
    assert months_to_reach(10, 0, -5) is None and months_to_reach(10, 0, 0) is None


def test_no_target_means_no_months():
    result = _run([IncomeChange(100)])
    assert result.months_to_target_before is None and result.months_to_target_after is None


@pytest.mark.parametrize(
    "adjustments",
    [
        [],
        [IncomeChange(100)] * 6,
        [CategoryChange("food", 10_001)],
        [CategoryChange("food", -10_001)],
        [CategoryChange("food", -100), CategoryChange("food", -200)],
        [IncomeChange(100), IncomeChange(200)],
        [CategoryChange("pets", -100)],
        [MonthlyAmount("expense", 0)],
    ],
)
def test_invalid_adjustment_sets_are_rejected(adjustments):
    with pytest.raises(ValueError):
        _run(adjustments)


def test_five_adjustments_are_allowed_and_a_zero_target_is_not():
    five = [CategoryChange("food", -100), IncomeChange(100)] + [MonthlyAmount("expense", 1)] * 3
    assert _run(five).expense_after_vnd == 18_000_000 - 35_000 + 3
    with pytest.raises(ValueError):
        _run([IncomeChange(100)], target_amount_vnd=0)
