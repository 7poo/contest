"""Read-only monthly forecast risk comparison on a finance snapshot.

This internal L6.1a service compares the snapshot's planned cashflow with a
stress view of one forecast month. It replaces only that month's planned
occurrences with the forecast totals, preserves every planned occurrence
outside the month through the requested horizon, and delegates balance and
reserve calculations to ``finance.safe_to_spend``.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from typing import Literal

from .finance import CashItem, Snapshot, _occurrences, safe_to_spend


class ForecastRiskError(ValueError):
    """Base error for invalid or ineligible monthly forecast risk inputs."""


class ForecastMonthIneligibleError(ForecastRiskError):
    """The forecast month is partial, has started, or exceeds the horizon."""


class ForecastSnapshotMismatchError(ForecastRiskError):
    """The monthly forecast was produced from a different snapshot."""


class InvalidMonthlyForecastError(ForecastRiskError):
    """The forecast totals or provenance are malformed."""


@dataclass(frozen=True)
class MonthlyForecast:
    """Integer income/expense totals and provenance for one calendar month.

    ``month_start`` must be the first calendar day of the forecast month.
    ``cutoff_date`` is optional because some baseline result types do not
    expose it; when supplied it must precede the forecast and be no later
    than the snapshot date.
    """

    snapshot_id: str
    month_start: date
    predicted_income_vnd: int
    predicted_expense_vnd: int
    source: str
    basis: str
    seed_version: str | None = None
    cutoff_date: date | None = None
    predicted_cash_outflow_vnd: int | None = None


@dataclass(frozen=True)
class ForecastRiskSummary:
    """The reserve-risk outputs needed to compare planned and stress cases."""

    horizon_date: date
    reserve_vnd: int
    available_vnd: int
    shortfall_vnd: int
    minimum_balance_vnd: int


@dataclass(frozen=True)
class ForecastRiskAssumptions:
    """Recorded calendar assumptions used for the forecast stress case."""

    expense_date: date
    income_date: date
    forecast_month_plan_replaced: bool
    planned_outside_month_retained: bool
    stress_outflow_vnd: int
    stress_outflow_metric: Literal["cash_outflow", "legacy_predicted_expense"]


@dataclass(frozen=True)
class ForecastRiskComparison:
    """Planned/stress risk summaries with snapshot and forecast provenance."""

    snapshot_id: str
    forecast_month_start: date
    forecast_month_end: date
    horizon_date: date
    source: str
    basis: str
    seed_version: str | None
    cutoff_date: date | None
    planned: ForecastRiskSummary
    stress: ForecastRiskSummary
    assumptions: ForecastRiskAssumptions


def _validate_inputs(
    snapshot: Snapshot,
    forecast: MonthlyForecast,
    horizon_date: date,
) -> date:
    if type(forecast.month_start) is not date or forecast.month_start.day != 1:
        raise ForecastMonthIneligibleError("forecast month must start on its first calendar day")
    if type(horizon_date) is not date:
        raise ForecastRiskError("horizon_date must be a calendar date")
    if type(snapshot.as_of) is not date:
        raise ForecastRiskError("snapshot.as_of must be a calendar date")
    if type(snapshot.balance_vnd) is not int:
        raise ForecastRiskError("snapshot balance must be integer VND")
    if type(snapshot.reserve_vnd) is not int or snapshot.reserve_vnd < 0:
        raise ForecastRiskError("snapshot reserve must be a nonnegative integer VND amount")
    if any(type(item.amount_vnd) is not int for item in snapshot.items):
        raise ForecastRiskError("planned amounts must be integer VND")

    if forecast.predicted_cash_outflow_vnd is None:
        totals_to_validate = (
            ("predicted_income_vnd", forecast.predicted_income_vnd),
            ("predicted_expense_vnd", forecast.predicted_expense_vnd),
        )
    else:
        if type(forecast.predicted_expense_vnd) is not int:
            raise InvalidMonthlyForecastError(
                "predicted_expense_vnd must be an integer VND amount"
            )
        totals_to_validate = (("predicted_income_vnd", forecast.predicted_income_vnd),)
        gross_outflow = forecast.predicted_cash_outflow_vnd
        if type(gross_outflow) is not int or gross_outflow < 0:
            raise InvalidMonthlyForecastError(
                "predicted_cash_outflow_vnd must be a nonnegative integer VND amount"
            )
    for field_name, amount in totals_to_validate:
        if type(amount) is not int or amount < 0:
            raise InvalidMonthlyForecastError(
                f"{field_name} must be a nonnegative integer VND amount"
            )
    if not forecast.snapshot_id or forecast.snapshot_id != snapshot.id:
        raise ForecastSnapshotMismatchError("forecast snapshot_id does not match the snapshot")
    if not isinstance(forecast.source, str) or not forecast.source.strip():
        raise InvalidMonthlyForecastError("forecast source provenance is required")
    if not isinstance(forecast.basis, str) or not forecast.basis.strip():
        raise InvalidMonthlyForecastError("forecast basis is required")
    if forecast.seed_version is not None and (
        not isinstance(forecast.seed_version, str) or not forecast.seed_version.strip()
    ):
        raise InvalidMonthlyForecastError("seed_version must be a nonempty string when supplied")

    if forecast.month_start <= snapshot.as_of:
        raise ForecastMonthIneligibleError(
            "forecast month must be a full future month after snapshot.as_of"
        )

    month_end = date(
        forecast.month_start.year,
        forecast.month_start.month,
        calendar.monthrange(forecast.month_start.year, forecast.month_start.month)[1],
    )
    if horizon_date < month_end:
        raise ForecastMonthIneligibleError(
            "horizon_date must include the full forecast month"
        )
    if forecast.cutoff_date is not None:
        if type(forecast.cutoff_date) is not date:
            raise InvalidMonthlyForecastError("cutoff_date must be a calendar date")
        if forecast.cutoff_date > snapshot.as_of:
            raise InvalidMonthlyForecastError("forecast cutoff cannot be after snapshot.as_of")
        # An eligible month starts after as_of, so cutoff <= as_of also proves
        # cutoff < month_start without a separate, unreachable condition.
    return month_end


def _risk_summary(snapshot: Snapshot, horizon_date: date) -> ForecastRiskSummary:
    result = safe_to_spend(snapshot, horizon_date)
    return ForecastRiskSummary(
        horizon_date=horizon_date,
        reserve_vnd=result["reserve_vnd"],
        available_vnd=result["available_vnd"],
        shortfall_vnd=result["shortfall_vnd"],
        minimum_balance_vnd=result["minimum_balance_vnd"],
    )


def _stress_snapshot(
    snapshot: Snapshot,
    forecast: MonthlyForecast,
    month_end: date,
    horizon_date: date,
) -> Snapshot:
    outside_month: list[CashItem] = []
    for item in snapshot.items:
        for occurrence in _occurrences(item, snapshot.as_of, horizon_date):
            if forecast.month_start <= occurrence <= month_end:
                continue
            # Materialize each exact occurrence as a one-off. This retains all
            # outside-month effects through this horizon, including monthly
            # recurrences, without carrying the replaced occurrence forward.
            outside_month.append(CashItem(occurrence, item.amount_vnd, item.label))

    stress_items = tuple(outside_month) + (
        CashItem(
            forecast.month_start,
            -(
                forecast.predicted_expense_vnd
                if forecast.predicted_cash_outflow_vnd is None
                else forecast.predicted_cash_outflow_vnd
            ),
            "forecast cash outflow",
        ),
        CashItem(month_end, forecast.predicted_income_vnd, "forecast income"),
    )
    return Snapshot(
        id=snapshot.id,
        as_of=snapshot.as_of,
        balance_vnd=snapshot.balance_vnd,
        reserve_vnd=snapshot.reserve_vnd,
        items=stress_items,
    )


def forecast_stress_snapshot(
    snapshot: Snapshot,
    forecast: MonthlyForecast,
    horizon_date: date,
) -> Snapshot:
    """Return the validated forecast-stress view used by the risk comparison.

    Draft-time allocation checks use this same replacement calendar, then
    add the optimizer's already-computed integer goal allocations and run
    them through ``safe_to_spend``. Keeping construction here ensures that
    later checks use the same month-end, recurrence expansion, and outside-
    month cashflow rules as ``compare_monthly_forecast_risk``.
    """
    month_end = _validate_inputs(snapshot, forecast, horizon_date)
    return _stress_snapshot(snapshot, forecast, month_end, horizon_date)


def compare_monthly_forecast_risk(
    snapshot: Snapshot,
    forecast: MonthlyForecast,
    horizon_date: date,
) -> ForecastRiskComparison:
    """Compare planned reserve risk with a conservative forecast-month stress.

    The forecast must use ``snapshot.id``, represent a whole month beginning
    strictly after ``snapshot.as_of``, and fit completely within
    ``horizon_date``. The planned case uses the unchanged snapshot. In the
    stress case, all planned occurrences in the forecast month are replaced
    by the forecast's expense total on day one and income total on month-end;
    occurrences outside the month are retained through the horizon.
    """
    month_end = _validate_inputs(snapshot, forecast, horizon_date)
    planned = _risk_summary(snapshot, horizon_date)
    stress_snapshot = _stress_snapshot(snapshot, forecast, month_end, horizon_date)
    stress = _risk_summary(stress_snapshot, horizon_date)
    return ForecastRiskComparison(
        snapshot_id=snapshot.id,
        forecast_month_start=forecast.month_start,
        forecast_month_end=month_end,
        horizon_date=horizon_date,
        source=forecast.source,
        basis=forecast.basis,
        seed_version=forecast.seed_version,
        cutoff_date=forecast.cutoff_date,
        planned=planned,
        stress=stress,
        assumptions=ForecastRiskAssumptions(
            expense_date=forecast.month_start,
            income_date=month_end,
            forecast_month_plan_replaced=True,
            planned_outside_month_retained=True,
            stress_outflow_vnd=(
                forecast.predicted_expense_vnd
                if forecast.predicted_cash_outflow_vnd is None
                else forecast.predicted_cash_outflow_vnd
            ),
            stress_outflow_metric=(
                "legacy_predicted_expense"
                if forecast.predicted_cash_outflow_vnd is None
                else "cash_outflow"
            ),
        ),
    )
