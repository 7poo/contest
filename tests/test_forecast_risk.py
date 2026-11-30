"""Business invariants for the internal forecast-month risk comparison."""

from dataclasses import replace
from datetime import date

import pytest
from fintwin.finance import CashItem, Snapshot
from fintwin.forecast_risk import (
    ForecastMonthIneligibleError,
    ForecastSnapshotMismatchError,
    InvalidMonthlyForecastError,
    MonthlyForecast,
    compare_monthly_forecast_risk,
)


def _forecast(
    *,
    snapshot_id="snapshot-v2",
    month_start=date(2026, 12, 1),
    income=2,
    expense=1,
    cutoff_date=date(2026, 10, 31),
):
    return MonthlyForecast(
        snapshot_id=snapshot_id,
        month_start=month_start,
        predicted_income_vnd=income,
        predicted_expense_vnd=expense,
        source="ledger",
        basis="synthetic",
        seed_version="demo-ledger-v2",
        cutoff_date=cutoff_date,
    )


def test_risk_comparison_replaces_only_target_month_and_preserves_recurring_outside():
    snapshot = Snapshot(
        id="snapshot-v2",
        as_of=date(2026, 11, 28),
        balance_vnd=35,
        reserve_vnd=15,
        items=(
            CashItem(date(2026, 11, 29), 10, "one-off credit"),
            CashItem(date(2026, 12, 1), 20, "salary", "monthly"),
            CashItem(date(2026, 12, 15), -40, "rent", "monthly"),
        ),
    )
    before = snapshot

    result = compare_monthly_forecast_risk(snapshot, _forecast(), date(2027, 1, 31))

    assert result.snapshot_id == snapshot.id
    assert result.forecast_month_start == date(2026, 12, 1)
    assert result.forecast_month_end == date(2026, 12, 31)
    assert result.horizon_date == date(2027, 1, 31)
    assert result.source == "ledger"
    assert result.basis == "synthetic"
    assert result.seed_version == "demo-ledger-v2"
    assert result.cutoff_date == date(2026, 10, 31)
    assert result.planned.minimum_balance_vnd == 5
    assert result.planned.reserve_vnd == 15
    assert result.planned.available_vnd == 0
    assert result.planned.shortfall_vnd == 10
    assert result.stress.minimum_balance_vnd == 26
    assert result.stress.reserve_vnd == 15
    assert result.stress.available_vnd == 11
    assert result.stress.shortfall_vnd == 0
    assert result.assumptions.expense_date == date(2026, 12, 1)
    assert result.assumptions.income_date == date(2026, 12, 31)
    assert result.assumptions.forecast_month_plan_replaced is True
    assert result.assumptions.planned_outside_month_retained is True
    assert snapshot == before


def test_stress_places_expense_on_first_day_before_month_end_income():
    snapshot = Snapshot(
        id="same-snapshot",
        as_of=date(2026, 11, 28),
        balance_vnd=100,
        reserve_vnd=10,
        items=(),
    )
    forecast = _forecast(
        snapshot_id=snapshot.id,
        income=100,
        expense=100,
        cutoff_date=None,
    )

    result = compare_monthly_forecast_risk(snapshot, forecast, date(2026, 12, 31))

    assert result.stress.minimum_balance_vnd == 0
    assert result.stress.shortfall_vnd == 10
    assert result.stress.available_vnd == 0
    assert result.cutoff_date is None


def test_snapshot_as_of_november_28_rejects_forecast_month_november():
    snapshot = Snapshot(
        id="snapshot-v2",
        as_of=date(2026, 11, 28),
        balance_vnd=100,
        reserve_vnd=10,
        items=(),
    )
    forecast = _forecast(month_start=date(2026, 11, 1))

    with pytest.raises(ForecastMonthIneligibleError, match="full future month"):
        compare_monthly_forecast_risk(snapshot, forecast, date(2026, 11, 30))


def test_forecast_month_must_start_on_first_and_fit_whole_horizon():
    snapshot = Snapshot(
        id="snapshot-v2",
        as_of=date(2026, 11, 28),
        balance_vnd=100,
        reserve_vnd=10,
        items=(),
    )

    with pytest.raises(ForecastMonthIneligibleError, match="first calendar day"):
        compare_monthly_forecast_risk(
            snapshot,
            _forecast(month_start=date(2026, 12, 15)),
            date(2027, 1, 31),
        )
    with pytest.raises(ForecastMonthIneligibleError, match="full forecast month"):
        compare_monthly_forecast_risk(
            snapshot,
            _forecast(),
            date(2026, 12, 30),
        )


def test_forecast_must_match_snapshot_and_cutoff_must_precede_snapshot_and_month():
    snapshot = Snapshot(
        id="snapshot-v2",
        as_of=date(2026, 11, 28),
        balance_vnd=100,
        reserve_vnd=10,
        items=(),
    )
    with pytest.raises(ForecastSnapshotMismatchError):
        compare_monthly_forecast_risk(
            snapshot, _forecast(snapshot_id="other-snapshot"), date(2026, 12, 31)
        )

    for cutoff in (date(2026, 11, 29), date(2026, 12, 1)):
        with pytest.raises(InvalidMonthlyForecastError, match="cutoff"):
            compare_monthly_forecast_risk(
                snapshot,
                _forecast(cutoff_date=cutoff),
                date(2026, 12, 31),
            )


@pytest.mark.parametrize("amount", [-1, 1.5, True])
def test_forecast_totals_must_be_nonnegative_integer_vnd(amount):
    snapshot = Snapshot(
        id="snapshot-v2",
        as_of=date(2026, 11, 28),
        balance_vnd=100,
        reserve_vnd=10,
        items=(),
    )
    forecast = replace(_forecast(), predicted_expense_vnd=amount)

    with pytest.raises(InvalidMonthlyForecastError, match="nonnegative integer VND"):
        compare_monthly_forecast_risk(snapshot, forecast, date(2026, 12, 31))


def test_zero_forecast_amounts_are_valid_and_cutoff_cannot_follow_snapshot():
    snapshot = Snapshot(
        id="snapshot-v2",
        as_of=date(2026, 11, 28),
        balance_vnd=100,
        reserve_vnd=10,
        items=(),
    )
    zero_forecast = _forecast(income=0, expense=0)
    result = compare_monthly_forecast_risk(snapshot, zero_forecast, date(2026, 12, 31))
    assert result.stress.minimum_balance_vnd == 100

    with pytest.raises(InvalidMonthlyForecastError, match="after snapshot.as_of"):
        compare_monthly_forecast_risk(
            snapshot,
            _forecast(cutoff_date=date(2026, 11, 29)),
            date(2026, 12, 31),
        )


def test_gross_cash_outflow_keeps_bill_split_stress_constant_and_allows_negative_personal_net():
    snapshot = Snapshot(
        id="snapshot-v2",
        as_of=date(2026, 11, 28),
        balance_vnd=100,
        reserve_vnd=10,
        items=(),
    )
    unsplit = replace(
        _forecast(snapshot_id=snapshot.id, income=100, expense=100),
        predicted_cash_outflow_vnd=100,
    )
    split = replace(
        _forecast(snapshot_id=snapshot.id, income=100, expense=20),
        predicted_cash_outflow_vnd=100,
    )
    unsplit_result = compare_monthly_forecast_risk(snapshot, unsplit, date(2026, 12, 31))
    split_result = compare_monthly_forecast_risk(snapshot, split, date(2026, 12, 31))

    assert split_result.stress == unsplit_result.stress
    assert split_result.assumptions.stress_outflow_vnd == 100
    assert split_result.assumptions.stress_outflow_metric == "cash_outflow"

    refund_heavy = replace(split, predicted_expense_vnd=-50, predicted_cash_outflow_vnd=0)
    refund_result = compare_monthly_forecast_risk(
        snapshot, refund_heavy, date(2026, 12, 31)
    )
    assert refund_result.assumptions.stress_outflow_vnd == 0
