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


def test_monthly_recurrence_expands_past_the_first_occurrence():
    """B05.1: a `recurrence='monthly'` item must repeat every month up to the
    horizon, not fire once on its own due_date.

    Hand-computed running balance for the frozen fixture (35,000,000 start,
    8,000,000 pre-salary expense on 2026-11-29, 20,000,000 salary monthly
    from 2026-12-01, 12,000,000 essentials monthly from 2026-12-15) out to a
    ~6-month horizon of 2027-05-01:

        2026-11-28  (start)                         35,000,000
        2026-11-29  -8,000,000  (pre-salary, once)   27,000,000
        2026-12-01  +20,000,000 (salary #1)          47,000,000
        2026-12-15  -12,000,000 (essentials #1)      35,000,000
        2027-01-01  +20,000,000 (salary #2)          55,000,000
        2027-01-15  -12,000,000 (essentials #2)      43,000,000
        2027-02-01  +20,000,000 (salary #3)          63,000,000
        2027-02-15  -12,000,000 (essentials #3)      51,000,000
        2027-03-01  +20,000,000 (salary #4)          71,000,000
        2027-03-15  -12,000,000 (essentials #4)      59,000,000
        2027-04-01  +20,000,000 (salary #5)          79,000,000
        2027-04-15  -12,000,000 (essentials #5)      67,000,000
        2027-05-01  +20,000,000 (salary #6)          87,000,000

    Six salary occurrences and five essentials occurrences land on or before
    the horizon (essentials #6 would be 2027-05-15, past it). Net check:
    35,000,000 - 8,000,000 + 6*20,000,000 - 5*12,000,000 = 87,000,000, which
    matches the running total above. The lowest point in the whole series is
    still the 27,000,000 right after the one-off pre-salary expense (every
    later trough is 8,000,000 higher than the one before it), so
    available_vnd/shortfall_vnd at this horizon are unchanged from the
    original single-month fixture (12,000,000 / 0) -- proving the fix
    doesn't just add a bigger number, it tracks the full repeating cycle.

    Before B05.1, `cashflow()` had no concept of `recurrence` at all, so a
    caller going through `app.py`'s `_finance_snapshot()` (DB-backed items)
    would have seen only the first salary/essentials occurrence and then
    nothing -- this test exercises the same `finance.py` engine functions
    that fix now lives in.
    """
    snapshot = demo_snapshot()
    horizon = date(2027, 5, 1)
    result = safe_to_spend(snapshot, horizon)

    assert result["minimum_balance_vnd"] == 27_000_000
    assert result["available_vnd"] == 12_000_000
    assert result["shortfall_vnd"] == 0

    final_point = result["series"][-1]
    assert final_point["date"] == "2027-05-01"
    assert final_point["balance_vnd"] == 87_000_000
    # start + 1 pre-salary + 6 salary occurrences + 5 essentials occurrences,
    # no two of which land on the same calendar date.
    assert len(result["series"]) == 13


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
