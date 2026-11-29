from datetime import date, timedelta

import pytest
from fintwin.finance import Snapshot, cashflow, demo_snapshot
from fintwin.forecasting import forecast_cashflow


def test_median_series_matches_cashflow_exactly_on_the_demo_fixture():
    """IL02's core requirement: the median must be `finance.cashflow()`'s own
    projection, reused point for point -- never a second, divergent computation of
    the same balance. Hand-verified against the live function, not a copy of its
    internals or a hardcoded number (same discipline `test_finance.py` and
    `test_optimizer.py` use for their own fixtures).
    """
    snapshot = demo_snapshot()
    horizon = date(2027, 3, 1)

    expected = cashflow(snapshot, horizon)
    result = forecast_cashflow(snapshot, horizon)

    assert [point.date for point in result.series] == [point.date for point in expected]
    assert [point.median_vnd for point in result.series] == [
        point.balance_vnd for point in expected
    ]
    assert result.snapshot_id == snapshot.id
    assert result.as_of == snapshot.as_of
    assert result.horizon_date == horizon


def test_band_is_non_degenerate_and_never_shrinks_as_the_horizon_extends():
    snapshot = demo_snapshot()
    result = forecast_cashflow(snapshot, date(2027, 3, 1))

    widths = []
    for point in result.series:
        assert point.p10_vnd <= point.median_vnd <= point.p90_vnd
        widths.append(point.p90_vnd - point.p10_vnd)

    assert all(width >= 0 for width in widths)
    assert widths == sorted(widths)  # never shrinks day over day
    # Non-degenerate: the band actually grows across this fixture, it isn't a
    # constant (e.g. always-zero) band that would also technically pass the above.
    assert widths[-1] > widths[0]


def test_as_of_point_carries_no_modeled_uncertainty():
    """Today's balance comes straight from the declared snapshot, not a forecast --
    it must never be shown with a nonzero band, unlike every later point.
    """
    snapshot = demo_snapshot()
    result = forecast_cashflow(snapshot, date(2027, 1, 1))

    first = result.series[0]
    assert first.date == snapshot.as_of
    assert first.p10_vnd == first.median_vnd == first.p90_vnd


def test_basis_is_always_synthetic():
    snapshot = demo_snapshot()
    for horizon in (date(2026, 11, 30), date(2027, 6, 1)):
        assert forecast_cashflow(snapshot, horizon).basis == "synthetic"


def test_horizon_before_as_of_raises_value_error_matching_cashflow():
    """`forecast_cashflow()` must not invent a different failure mode for this case
    than the rest of `finance.py`: `cashflow()` itself raises `ValueError` when the
    horizon precedes `as_of`, and `safe_to_spend()`/`simulate_purchase()` never catch
    or reword that error. This function must propagate the same error, not a bespoke
    one of its own.
    """
    snapshot = demo_snapshot()
    bad_horizon = snapshot.as_of - timedelta(days=1)

    with pytest.raises(ValueError):
        cashflow(snapshot, bad_horizon)  # the existing convention this must match
    with pytest.raises(ValueError):
        forecast_cashflow(snapshot, bad_horizon)


def test_amounts_are_integer_vnd_never_float():
    snapshot = demo_snapshot()
    result = forecast_cashflow(snapshot, date(2027, 3, 1))

    for point in result.series:
        assert isinstance(point.median_vnd, int)
        assert isinstance(point.p10_vnd, int)
        assert isinstance(point.p90_vnd, int)


def test_snapshot_with_no_declared_items_has_a_zero_width_band_throughout():
    """Edge case / failure-mode check: with nothing declared to size a plausible
    deviation against, the band must degenerate to zero width rather than invent a
    number from nothing -- and must still never violate `low <= median <= high`.
    """
    snapshot = Snapshot(
        id="empty-snapshot", as_of=date(2026, 1, 1), balance_vnd=1_000_000, reserve_vnd=0, items=()
    )
    result = forecast_cashflow(snapshot, date(2026, 6, 1))

    assert len(result.series) == 1  # cashflow() with no items has only the start point
    point = result.series[0]
    assert point.p10_vnd == point.median_vnd == point.p90_vnd == 1_000_000


def test_horizon_equal_to_as_of_returns_a_single_certain_point():
    snapshot = demo_snapshot()
    result = forecast_cashflow(snapshot, snapshot.as_of)

    assert len(result.series) == 1
    point = result.series[0]
    assert point.date == snapshot.as_of
    assert point.median_vnd == snapshot.balance_vnd
    assert point.p10_vnd == point.median_vnd == point.p90_vnd
