"""IL01: hand-verified tests for the L3 semantic metric registry.

Reuses the exact demo fixture `finance.demo_snapshot()` and `seed.py` already
share (35,000,000 balance, 15,000,000 reserve, the same three cashflow
items) via `seed.seed_demo_session()` -- no new fixture invented, per IL01's
own instruction and the same "hand-compute before trusting the code"
discipline `optimizer.py` (B06) used (see `docs/codemap.md`'s note about the
real LP scaling bug B06 caught that way).
"""

import pytest
from fintwin.db_schema import metadata
from fintwin.seed import seed_demo_session
from fintwin.semantic.registry import (
    InvalidPeriodError,
    MetricResult,
    UnknownFilterError,
    UnknownMetricError,
    UnknownSessionError,
    query_metric,
)
from sqlalchemy import create_engine


def _seeded_engine(tmp_path, name="semantic.db"):
    """Fresh SQLite file (same pattern `tests/test_api.py` uses), seeded via
    the real `seed.seed_demo_session()` -- the same function `POST
    /demo/session` calls, so this is the identical fixture `finance.py`'s
    own tests hand-verify against, not a parallel one invented here."""
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / name}")
    metadata.create_all(engine)
    session_id = "semantic-test-session"
    with engine.begin() as connection:
        seed_demo_session(connection, session_id=session_id, snapshot_id="semantic-test-snapshot")
    return engine, session_id


# --- Hand computation for the fixed window 2026-11-01..2026-12-31 ----------
#
# Seeded cashflow_items (seed.seed_demo_session(), identical amounts/dates/
# recurrence to finance.demo_snapshot() -- see docs/codemap.md's note that
# both must stay in sync):
#   expense   8,000,000  due 2026-11-29  recurrence=none    label="pre-salary essentials"
#   income   20,000,000  due 2026-12-01  recurrence=monthly label="salary"
#   expense  12,000,000  due 2026-12-15  recurrence=monthly label="monthly essentials"
#
# Occurrences actually landing inside [2026-11-01, 2026-12-31]:
#   - "pre-salary essentials": recurrence=none, its only occurrence is its
#     own due_date, 2026-11-29 -- inside the window. Contributes once.
#   - "salary" (monthly, first due_date 2026-12-01): occurrence k=0 is
#     2026-12-01 (inside); occurrence k=1 would be 2027-01-01, which is
#     past 2026-12-31, so it does not land in this window. One occurrence.
#   - "monthly essentials" (monthly, first due_date 2026-12-15): occurrence
#     k=0 is 2026-12-15 (inside); k=1 would be 2027-01-15, past the window.
#     One occurrence.
#
# So, by hand: total income = 20,000,000. total expense = 8,000,000 (pre-
# salary) + 12,000,000 (monthly essentials) = 20,000,000.
#   net_cashflow = income - expense = 20,000,000 - 20,000,000 = 0
#   savings_rate = 1 - expense/income = 1 - (20,000,000 / 20,000,000)
#                = 1 - 1 = 0.0
#   actual_expense, no filter                          = 20,000,000
#   actual_expense, category="pre-salary essentials"   =  8,000,000
#   actual_expense, category="monthly essentials"      = 12,000,000
_WINDOW = "2026-11-01:2026-12-31"


def test_net_cashflow_matches_hand_computation(tmp_path):
    engine, session_id = _seeded_engine(tmp_path)
    result = query_metric(engine, session_id, "net_cashflow", {}, _WINDOW)
    assert isinstance(result, MetricResult)
    assert result.value == 0
    assert isinstance(result.value, int)  # AGENTS.md: integer VND, never float
    assert result.unit == "vnd"
    assert result.snapshot_id == "semantic-test-snapshot"
    assert result.period_start == "2026-11-01"
    assert result.period_end == "2026-12-31"


def test_actual_expense_total_and_category_filter_match_hand_computation(tmp_path):
    engine, session_id = _seeded_engine(tmp_path)

    total = query_metric(engine, session_id, "actual_expense", {}, _WINDOW)
    assert total.value == 20_000_000
    assert isinstance(total.value, int)

    pre_salary = query_metric(
        engine, session_id, "actual_expense", {"category": "pre-salary essentials"}, _WINDOW
    )
    assert pre_salary.value == 8_000_000

    essentials = query_metric(
        engine, session_id, "actual_expense", {"category": "monthly essentials"}, _WINDOW
    )
    assert essentials.value == 12_000_000


def test_savings_rate_matches_hand_computation(tmp_path):
    engine, session_id = _seeded_engine(tmp_path)
    result = query_metric(engine, session_id, "savings_rate", {}, _WINDOW)
    assert result.value == pytest.approx(0.0)
    assert result.unit == "ratio"


def test_current_month_relative_to_snapshot_as_of_not_wall_clock(tmp_path):
    """as_of for the seeded snapshot is 2026-11-28 (seed.py), so
    'current_month' must resolve to calendar November 2026 -- using
    today's real wall-clock date here would be wrong regardless of when
    this test happens to run, since all financial dates in this app are
    relative to the snapshot's own as_of, never datetime.now().

    Hand check for November 2026: only the one-off pre-salary expense
    (2026-11-29) falls inside it -- the monthly salary/essentials items'
    first occurrence is in December, so neither recurs into November.
    income=0, expense=8,000,000, so net_cashflow=-8,000,000 and
    actual_expense=8,000,000 (savings_rate's income=0 case is covered by
    its own dedicated test below, not asserted here).
    """
    engine, session_id = _seeded_engine(tmp_path)

    net = query_metric(engine, session_id, "net_cashflow", {}, "current_month")
    assert net.value == -8_000_000
    assert net.period_start == "2026-11-01"
    assert net.period_end == "2026-11-30"

    expense = query_metric(engine, session_id, "actual_expense", {}, "current_month")
    assert expense.value == 8_000_000


def test_previous_month_relative_to_snapshot_as_of(tmp_path):
    """as_of is 2026-11-28, so 'previous_month' must resolve to October
    2026 -- none of the three seeded items land there at all (the one-off
    item's due_date is 2026-11-29, and both monthly items' first occurrence
    is in December, so neither has started recurring yet). Hand check:
    income=0, expense=0, so net_cashflow=0 and actual_expense=0 (distinct
    from the window-1/December cases above, which hand-check to nonzero
    values -- this specifically exercises the all-zero edge case for the
    one accepted period form, 'previous_month', no other test covers)."""
    engine, session_id = _seeded_engine(tmp_path)

    net = query_metric(engine, session_id, "net_cashflow", {}, "previous_month")
    assert net.value == 0
    assert net.period_start == "2026-10-01"
    assert net.period_end == "2026-10-31"

    expense = query_metric(engine, session_id, "actual_expense", {}, "previous_month")
    assert expense.value == 0


def test_savings_rate_is_clamped_to_zero_when_income_is_zero(tmp_path):
    engine, session_id = _seeded_engine(tmp_path)
    result = query_metric(engine, session_id, "savings_rate", {}, "current_month")
    assert result.value == 0.0


def test_compare_period_reports_both_values_and_an_integer_delta(tmp_path):
    """December 2026 alone: the salary occurrence (2026-12-01, +20,000,000)
    minus the monthly-essentials occurrence (2026-12-15, -12,000,000) nets
    to 8,000,000 (hand check: 20,000,000 - 12,000,000 = 8,000,000).
    'current_month' (November 2026, see above) is -8,000,000, so the delta
    is 8,000,000 - (-8,000,000) = 16,000,000."""
    engine, session_id = _seeded_engine(tmp_path)
    result = query_metric(
        engine, session_id, "net_cashflow", {}, "2026-12-01:2026-12-31", compare="current_month"
    )
    assert result.value == 8_000_000
    assert result.compare_period == "current_month"
    assert result.compare_value == -8_000_000
    assert result.delta == 16_000_000
    assert isinstance(result.delta, int)


def test_query_metric_accepts_an_already_open_connection(tmp_path):
    """Mirrors `repository.py`'s own Engine-or-Connection flexibility."""
    engine, session_id = _seeded_engine(tmp_path)
    with engine.connect() as connection:
        result = query_metric(connection, session_id, "net_cashflow", {}, _WINDOW)
    assert result.value == 0


def test_unknown_metric_is_rejected_with_a_typed_error_not_silently_ignored(tmp_path):
    engine, session_id = _seeded_engine(tmp_path)
    with pytest.raises(UnknownMetricError):
        query_metric(engine, session_id, "not_a_real_metric", {}, _WINDOW)


def test_unknown_category_is_rejected_with_a_typed_error(tmp_path):
    engine, session_id = _seeded_engine(tmp_path)
    with pytest.raises(UnknownFilterError):
        query_metric(
            engine, session_id, "actual_expense", {"category": "free text injection"}, _WINDOW
        )


def test_filter_not_supported_by_this_metric_is_rejected(tmp_path):
    """net_cashflow declares no filters in metrics.yaml -- passing one must
    be rejected explicitly, not silently dropped."""
    engine, session_id = _seeded_engine(tmp_path)
    with pytest.raises(UnknownFilterError):
        query_metric(engine, session_id, "net_cashflow", {"category": "salary"}, _WINDOW)


def test_malformed_period_is_rejected_with_a_typed_error(tmp_path):
    engine, session_id = _seeded_engine(tmp_path)
    with pytest.raises(InvalidPeriodError):
        query_metric(engine, session_id, "net_cashflow", {}, "not_a_period")


def test_period_end_before_start_is_rejected(tmp_path):
    engine, session_id = _seeded_engine(tmp_path)
    with pytest.raises(InvalidPeriodError):
        query_metric(engine, session_id, "net_cashflow", {}, "2026-12-31:2026-11-01")


def test_malformed_compare_period_is_also_rejected(tmp_path):
    engine, session_id = _seeded_engine(tmp_path)
    with pytest.raises(InvalidPeriodError):
        query_metric(engine, session_id, "net_cashflow", {}, _WINDOW, compare="also_not_a_period")


def test_unknown_session_is_rejected_with_a_typed_error(tmp_path):
    engine, _ = _seeded_engine(tmp_path)
    with pytest.raises(UnknownSessionError):
        query_metric(engine, "no-such-session", "net_cashflow", {}, _WINDOW)


def test_sql_is_parameterized_not_string_built_from_a_hostile_category(tmp_path):
    """A `category` value shaped like a SQL-injection attempt must be
    rejected the same way any other unknown category is -- proving it is
    checked against the known-categories enum (and, since every WHERE
    clause in registry.py is a bound SQLAlchemy comparison, never capable
    of being interpreted as SQL), not interpolated into SQL text."""
    engine, session_id = _seeded_engine(tmp_path)
    hostile = "pre-salary essentials'; DROP TABLE cashflow_items; --"
    with pytest.raises(UnknownFilterError):
        query_metric(engine, session_id, "actual_expense", {"category": hostile}, _WINDOW)

    # The table must still be fully intact and query-able afterward.
    still_works = query_metric(engine, session_id, "actual_expense", {}, _WINDOW)
    assert still_works.value == 20_000_000
