from datetime import date

import pytest
from fintwin.finance import CashItem, Snapshot, demo_snapshot, safe_to_spend, simulate_purchase


def test_contest_fixture_safe_spend_and_cash_purchase():
    snapshot = demo_snapshot()
    safe = safe_to_spend(snapshot, date(2026, 11, 30))
    assert safe["available_vnd"] == 12_000_000
    assert safe["shortfall_vnd"] == 0
    cash = simulate_purchase(
        snapshot,
        amount_vnd=25_000_000,
        payment_type="cash",
        purchase_date=date(2026, 11, 28),
        horizon_date=date(2026, 11, 30),
    )
    assert cash["minimum_balance_vnd"] == 2_000_000
    assert cash["reserve_shortfall_vnd"] == 13_000_000


def test_installment_schedule_and_monthly_headroom():
    result = simulate_purchase(
        demo_snapshot(),
        amount_vnd=25_000_000,
        payment_type="installment",
        purchase_date=date(2026, 11, 28),
        first_due_date=date(2026, 12, 1),
        horizon_date=date(2027, 11, 1),
        term_months=12,
        total_fees_vnd=2_000_000,
    )
    assert result["total_cost_vnd"] == 27_000_000
    assert len(result["schedule"]) == 12
    assert all(item["amount_vnd"] == 2_250_000 for item in result["schedule"])
    assert 8_000_000 - result["schedule"][0]["amount_vnd"] == 5_750_000
    assert result["reserve_shortfall_vnd"] == 0
    assert result["minimum_balance_vnd"] == 27_000_000


def test_date_order_and_no_double_reserve_subtraction():
    snapshot = Snapshot(
        "s",
        date(2026, 11, 28),
        35_000_000,
        15_000_000,
        (
            CashItem(date(2026, 11, 29), -8_000_000, "rent"),
            CashItem(date(2026, 12, 1), 20_000_000, "salary"),
        ),
    )
    assert safe_to_spend(snapshot, date(2026, 12, 1))["available_vnd"] == 12_000_000


def test_same_day_income_and_expense_are_net_daily():
    snapshot = Snapshot(
        "s",
        date(2026, 11, 28),
        20_000_000,
        15_000_000,
        (
            CashItem(date(2026, 11, 29), -10_000_000, "bill"),
            CashItem(date(2026, 11, 29), 10_000_000, "income"),
        ),
    )
    assert safe_to_spend(snapshot, date(2026, 11, 29))["available_vnd"] == 5_000_000


@pytest.mark.parametrize(
    "kwargs",
    [
        {"amount_vnd": -1, "payment_type": "cash"},
        {
            "amount_vnd": 25_000_000,
            "payment_type": "installment",
            "term_months": 0,
            "total_fees_vnd": 0,
            "first_due_date": date(2026, 12, 1),
        },
        {
            "amount_vnd": 25_000_000,
            "payment_type": "installment",
            "term_months": 12,
            "first_due_date": date(2026, 12, 1),
        },
    ],
)
def test_invalid_purchase_is_rejected(kwargs):
    with pytest.raises(ValueError):
        simulate_purchase(
            demo_snapshot(),
            purchase_date=date(2026, 11, 28),
            horizon_date=date(2027, 11, 1),
            **kwargs,
        )
