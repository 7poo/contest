"""IL01 ledger-source metrics checked against hand-summed mock fixtures."""

import hashlib
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fintwin.db_schema import (
    demo_datasets,
    financial_snapshots,
    ledger_extended_transaction_semantics,
    ledger_transaction_semantics,
    ledger_transactions,
    metadata,
    sessions,
)
from fintwin.seed import SEED_VERSION, seed_demo_session
from fintwin.semantic.registry import (
    InvalidGroupingError,
    InvalidPeriodError,
    LedgerDatasetNotFound,
    UnknownFilterError,
    query_metric,
)
from sqlalchemy import create_engine, select

_OCTOBER = "2026-10-01:2026-10-31"


def _insert_extra_ledger_row(
    connection,
    *,
    session_id: str,
    transaction_type: str,
    direction: str,
    amount_vnd: int,
    transaction_date: date,
    category: str,
    label: str,
) -> None:
    """Insert one ledger row of a type `seed_demo_session()` never generates.

    Test-only fixture helper (see HANDOFF.md / the task boundary that asked
    for this instead of changing `seed_demo_session()`'s documented output):
    `internal_transfer`/`refund`/`debt_principal_repayment`/`paid_on_behalf`
    rows are only exercised this way today, not by the real seed generator.
    Each row gets its own unique `row_key` so it never collides with the
    seeded dataset's `(dataset_id, row_key)` uniqueness constraint.
    """
    dataset = connection.execute(
        select(demo_datasets.c.id).where(demo_datasets.c.session_id == session_id)
    ).one()
    transaction_id = str(uuid4())
    connection.execute(
        ledger_transactions.insert().values(
            id=transaction_id,
            session_id=session_id,
            dataset_id=dataset.id,
            row_key=f"test-extra-{transaction_id}",
            transaction_date=transaction_date,
            direction=direction,
            amount_vnd=amount_vnd,
            category=category,
            label=label,
        )
    )
    semantics_table = (
        ledger_extended_transaction_semantics
        if transaction_type
        in {"internal_transfer", "refund", "debt_principal_repayment", "paid_on_behalf", "receivable"}
        else ledger_transaction_semantics
    )
    connection.execute(
        semantics_table.insert().values(
            transaction_id=transaction_id,
            transaction_type=transaction_type,
        )
    )


def _engine_with_profiles(tmp_path, *profiles):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'semantic-ledger.db'}")
    metadata.create_all(engine)
    session_ids = {}
    with engine.begin() as connection:
        for profile in profiles:
            session_id = f"ledger-{profile}"
            snapshot_id = f"snapshot-{profile}"
            seed_demo_session(
                connection,
                session_id=session_id,
                snapshot_id=snapshot_id,
                profile_id=profile,
            )
            session_ids[profile] = session_id
    return engine, session_ids


@pytest.mark.parametrize(
    ("profile", "income_vnd", "expense_vnd", "net_vnd", "savings_rate"),
    [
        ("standard", 20_000_000, 18_000_000, 2_000_000, 0.1),
        ("steady_salary", 25_000_000, 20_200_000, 4_800_000, 0.192),
        ("variable_income", 25_000_000, 18_000_000, 7_000_000, 0.28),
        ("tight_budget", 12_000_000, 11_000_000, 1_000_000, 1 / 12),
    ],
)
def test_ledger_metrics_match_hand_summed_october_profile(
    tmp_path, profile, income_vnd, expense_vnd, net_vnd, savings_rate
):
    engine, session_ids = _engine_with_profiles(tmp_path, profile)
    session_id = session_ids[profile]

    net = query_metric(engine, session_id, "net_cashflow", {}, _OCTOBER, source="ledger")
    expense = query_metric(engine, session_id, "actual_expense", {}, _OCTOBER, source="ledger")
    rate = query_metric(engine, session_id, "savings_rate", {}, _OCTOBER, source="ledger")

    assert net.value == income_vnd - expense_vnd == net_vnd
    assert type(net.value) is int
    assert expense.value == expense_vnd
    assert type(expense.value) is int
    assert rate.value == pytest.approx(savings_rate)
    assert rate.unit == "ratio"
    assert rate.metric_version == "v1"
    assert net.source == expense.source == rate.source == "ledger"
    assert net.basis == expense.basis == rate.basis == "synthetic"
    assert net.seed_version == expense.seed_version == rate.seed_version == SEED_VERSION


def test_ledger_category_and_compare_use_normalized_categories(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "variable_income")

    result = query_metric(
        engine,
        session_ids["variable_income"],
        "actual_expense",
        {"category": "medical"},
        "2026-09-01:2026-09-30",
        compare="previous_month",
        source="ledger",
    )

    # September includes one 5m medical extra; October has none. The
    # category is a normalized ledger code, not a planned cashflow label.
    assert result.value == 5_000_000
    assert result.compare_period == "previous_month"
    assert result.compare_value == 0
    assert result.delta == 5_000_000
    assert result.filters == {"category": "medical"}

    with pytest.raises(UnknownFilterError):
        query_metric(
            engine,
            session_ids["variable_income"],
            "actual_expense",
            {"category": "pre-salary essentials"},
            _OCTOBER,
            source="ledger",
        )


def test_ledger_period_outside_history_is_zero_and_does_not_fall_back(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard")
    session_id = session_ids["standard"]

    ledger = query_metric(
        engine,
        session_id,
        "net_cashflow",
        {},
        "current_month",
        compare="previous_month",
        source="ledger",
    )
    planned = query_metric(engine, session_id, "net_cashflow", {}, "current_month")

    # The ledger ends in October, so November has no actual transactions.
    # Planned cashflow has an 8m November expense and remains independent.
    assert ledger.value == 0
    assert ledger.compare_value == 2_000_000
    assert ledger.delta == -2_000_000
    assert planned.value == -8_000_000
    assert planned.source == "planned"
    assert planned.basis is None
    assert planned.seed_version is None


def test_ledger_dataset_and_rows_are_scoped_to_the_requested_session(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard", "tight_budget")

    standard = query_metric(
        engine, session_ids["standard"], "actual_expense", {}, _OCTOBER, source="ledger"
    )
    tight = query_metric(
        engine, session_ids["tight_budget"], "actual_expense", {}, _OCTOBER, source="ledger"
    )

    assert standard.value == 18_000_000
    assert tight.value == 11_000_000
    assert standard.session_id != tight.session_id


def test_legacy_session_without_a_ledger_has_a_typed_missing_dataset_error(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'legacy-session.db'}")
    metadata.create_all(engine)
    session_id = "legacy-without-ledger"
    snapshot_id = "legacy-snapshot"
    now = datetime.now(UTC)
    with engine.begin() as connection:
        connection.execute(
            sessions.insert().values(
                id=session_id,
                token_hash=hashlib.sha256(b"legacy-token").hexdigest(),
                expires_at=now + timedelta(days=1),
            )
        )
        connection.execute(
            financial_snapshots.insert().values(
                id=snapshot_id,
                session_id=session_id,
                version=1,
                as_of_date=date(2026, 11, 28),
                balance_vnd=1_000_000,
                reserve_vnd=0,
            )
        )
        connection.execute(
            sessions.update()
            .where(sessions.c.id == session_id)
            .values(current_snapshot_id=snapshot_id)
        )

    with pytest.raises(LedgerDatasetNotFound):
        query_metric(engine, session_id, "net_cashflow", {}, _OCTOBER, source="ledger")


def test_actual_expense_excludes_transfer_and_debt_and_nets_refund(tmp_path):
    """L2.2 slice: `internal_transfer`/`debt_principal_repayment`/
    `paid_on_behalf` are not consumption expense; `refund` nets against it.

    Baseline (no extra rows): October `actual_expense` for `standard` is
    18,000,000 (see the hand-summed parametrized test above). Every row
    added below is additive to the fixture, not a change to
    `seed_demo_session()`'s own output.
    """
    engine, session_ids = _engine_with_profiles(tmp_path, "standard")
    session_id = session_ids["standard"]

    with engine.begin() as connection:
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="internal_transfer",
            direction="expense",
            amount_vnd=400_000,
            transaction_date=date(2026, 10, 5),
            category="transport",
            label="Move to savings bucket",
        )
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="debt_principal_repayment",
            direction="expense",
            amount_vnd=2_000_000,
            transaction_date=date(2026, 10, 6),
            category="housing",
            label="Loan principal",
        )
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="paid_on_behalf",
            direction="expense",
            amount_vnd=300_000,
            transaction_date=date(2026, 10, 7),
            category="family_support",
            label="Chi ho a colleague",
        )
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="refund",
            direction="income",
            amount_vnd=500_000,
            transaction_date=date(2026, 10, 8),
            category="food",
            label="Refund for a returned item",
        )

    expense = query_metric(engine, session_id, "actual_expense", {}, _OCTOBER, source="ledger")
    net = query_metric(engine, session_id, "net_cashflow", {}, _OCTOBER, source="ledger")
    food_expense = query_metric(
        engine, session_id, "actual_expense", {"category": "food"}, _OCTOBER, source="ledger"
    )
    cash_outflow = query_metric(
        engine,
        session_id,
        "cash_outflow",
        {},
        _OCTOBER,
        source="ledger",
        metric_version="v2",
    )

    # 18,000,000 (unaffected categories) - 500,000 refund. The transfer,
    # debt repayment, and paid-on-behalf rows contribute nothing either way.
    assert expense.value == 17_500_000
    assert type(expense.value) is int

    # food: 3,500,000 fixture total - 500,000 refund landing in October.
    assert food_expense.value == 3_000_000

    # Net cash includes debt repayment/paid-on-behalf and refunds, but the
    # transfer leg is internal and does not appear as external in/out.
    # 2,000,000 baseline - 2,000,000 debt - 300,000 paid + 500,000 refund.
    assert net.value == 200_000
    # Gross cash outflow includes principal repayment and the amount paid on
    # behalf, but excludes the paired internal move and does not net a refund.
    assert cash_outflow.value == 20_300_000
    assert cash_outflow.metric_version == "v2"


def test_metric_v2_allows_negative_savings_rate_and_v1_remains_compatible(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard")
    session_id = session_ids["standard"]
    with engine.begin() as connection:
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="expense",
            direction="expense",
            amount_vnd=5_000_000,
            transaction_date=date(2026, 10, 20),
            category="food",
            label="Additional consumption expense",
        )

    legacy = query_metric(
        engine, session_id, "savings_rate", {}, _OCTOBER, source="ledger", metric_version="v1"
    )
    versioned = query_metric(
        engine, session_id, "savings_rate", {}, _OCTOBER, source="ledger", metric_version="v2"
    )

    # Income is 20m and consumption expense is 23m. V1 preserves its clamp;
    # v2 represents a 3m deficit as a -15% savings rate.
    assert legacy.value == 0.0
    assert legacy.metric_version == "v1"
    assert versioned.value == pytest.approx(-0.15)
    assert versioned.metric_version == "v2"


def test_metric_v2_returns_null_for_zero_denominator_and_null_comparison_delta(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard")
    result = query_metric(
        engine,
        session_ids["standard"],
        "savings_rate",
        {},
        "current_month",
        compare="previous_month",
        source="ledger",
        metric_version="v2",
    )

    # The ledger ends in October, so the current (November) period has no
    # recognized income. `null` means undefined; it must not masquerade as 0%.
    assert result.value is None
    assert result.compare_value == pytest.approx(0.1)
    assert result.delta is None


def test_unknown_metric_version_is_rejected_before_reading_data(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard")
    with pytest.raises(ValueError, match="malformed query_metric request"):
        query_metric(
            engine,
            session_ids["standard"],
            "savings_rate",
            {},
            _OCTOBER,
            source="ledger",
            metric_version="v99",
        )


def test_actual_expense_group_by_sums_to_value_with_new_transaction_types(tmp_path):
    """`group_by` must keep the contract's "tổng các nhóm bằng `value`"
    invariant even with the new transaction types mixed in."""
    engine, session_ids = _engine_with_profiles(tmp_path, "standard")
    session_id = session_ids["standard"]

    with engine.begin() as connection:
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="internal_transfer",
            direction="expense",
            amount_vnd=400_000,
            transaction_date=date(2026, 10, 5),
            category="transport",
            label="Move to savings bucket",
        )
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="refund",
            direction="income",
            amount_vnd=500_000,
            transaction_date=date(2026, 10, 8),
            category="food",
            label="Refund for a returned item",
        )

    by_category = query_metric(
        engine,
        session_id,
        "actual_expense",
        {},
        _OCTOBER,
        source="ledger",
        group_by="category",
    )

    groups = {group.key: group.value for group in by_category.groups}
    assert groups["food"] == 3_000_000  # 3,500,000 - 500,000 refund
    assert "transport" not in groups or groups["transport"] == 1_000_000  # internal_transfer excluded
    assert sum(group.value for group in by_category.groups) == by_category.value


def test_internal_transfer_and_refund_direction_is_validated(tmp_path):
    """`internal_transfer` may be either direction; `refund` must be income.

    `ledger_transaction_semantics`'s check constraint only validates the
    *type* enum, not the direction/type pairing -- that pairing is a
    `seed.py` business rule (`cash_movement_vnd`/`spending_vnd`), exercised
    directly here rather than only indirectly through `query_metric()`.
    """
    from fintwin.seed import cash_movement_vnd, spending_vnd

    # internal_transfer: both directions are valid cash movement, and
    # neither counts as consumption spending.
    assert cash_movement_vnd("expense", 400_000, "internal_transfer") == -400_000
    assert cash_movement_vnd("income", 400_000, "internal_transfer") == 400_000
    assert spending_vnd("internal_transfer", "expense", 400_000) == 0
    assert spending_vnd("internal_transfer", "income", 400_000) == 0

    # refund must be income; nets against expense (negative spending).
    assert cash_movement_vnd("income", 500_000, "refund") == 500_000
    assert spending_vnd("refund", "income", 500_000) == -500_000
    with pytest.raises(ValueError, match="requires income direction"):
        cash_movement_vnd("expense", 500_000, "refund")
    with pytest.raises(ValueError, match="requires income direction"):
        spending_vnd("refund", "expense", 500_000)

    # debt_principal_repayment / paid_on_behalf must be expense-direction
    # and never count as consumption spending.
    assert cash_movement_vnd("expense", 2_000_000, "debt_principal_repayment") == -2_000_000
    assert spending_vnd("debt_principal_repayment", "expense", 2_000_000) == 0
    assert cash_movement_vnd("expense", 300_000, "paid_on_behalf") == -300_000
    assert spending_vnd("paid_on_behalf", "expense", 300_000) == 0
    with pytest.raises(ValueError, match="requires expense direction"):
        cash_movement_vnd("income", 2_000_000, "debt_principal_repayment")

    # A receivable collection moves cash but is neither income for savings
    # rate nor consumption spending.
    assert cash_movement_vnd("income", 500_000, "receivable") == 500_000
    assert spending_vnd("receivable", "income", 500_000) == 0


def test_total_income_counts_only_salary_freelance_and_allowance(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard")
    session_id = session_ids["standard"]
    baseline = query_metric(engine, session_id, "total_income", {}, _OCTOBER, source="ledger")

    with engine.begin() as connection:
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="freelance_income",
            direction="income",
            amount_vnd=100_000,
            transaction_date=date(2026, 10, 4),
            category="freelance",
            label="Recognized freelance income",
        )
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="refund",
            direction="income",
            amount_vnd=200_000,
            transaction_date=date(2026, 10, 5),
            category="food",
            label="Refund is not income",
        )
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="receivable",
            direction="income",
            amount_vnd=300_000,
            transaction_date=date(2026, 10, 6),
            category="family_support",
            label="Collection is not income",
        )
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="internal_transfer",
            direction="income",
            amount_vnd=400_000,
            transaction_date=date(2026, 10, 7),
            category="shopping",
            label="Transfer is not income",
        )

    result = query_metric(engine, session_id, "total_income", {}, _OCTOBER, source="ledger")
    assert result.value == baseline.value + 100_000
    assert result.unit == "vnd"
    assert result.basis == "synthetic"


@pytest.mark.parametrize("metric", ["total_income", "actual_expense"])
def test_month_breakdown_crosses_years_zero_fills_and_sums_to_scalar(tmp_path, metric):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard")
    session_id = session_ids["standard"]
    period = "2025-12-15:2026-02-05"

    scalar = query_metric(engine, session_id, metric, {}, period, source="ledger")
    grouped = query_metric(
        engine, session_id, metric, {}, period, source="ledger", group_by="month"
    )

    assert grouped.group_by == "month"
    assert [(group.key, group.value) for group in grouped.groups] == [
        ("2025-12", grouped.groups[0].value),
        ("2026-01", grouped.groups[1].value),
        ("2026-02", grouped.groups[2].value),
    ]
    assert len(grouped.groups) == 3
    assert sum(group.value for group in grouped.groups) == scalar.value
    assert type(grouped.value) is int


def test_month_breakdown_returns_zero_bucket_for_months_without_observed_rows(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard")
    result = query_metric(
        engine,
        session_ids["standard"],
        "total_income",
        {},
        "2027-01-20:2027-03-02",
        source="ledger",
        group_by="month",
    )

    assert [(group.key, group.value) for group in result.groups] == [
        ("2027-01", 0),
        ("2027-02", 0),
        ("2027-03", 0),
    ]
    assert result.value == 0


def test_month_grouping_rejects_more_than_120_buckets_and_invalid_dates(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard")
    with pytest.raises(InvalidGroupingError, match="at most 120"):
        query_metric(
            engine,
            session_ids["standard"],
            "total_income",
            {},
            "1900-01-01:1910-01-31",
            source="ledger",
            group_by="month",
        )
    with pytest.raises(InvalidPeriodError, match="invalid calendar date"):
        query_metric(
            engine,
            "session-does-not-exist",
            "total_income",
            {},
            "9999-02-30:9999-02-30",
            source="ledger",
            group_by="month",
        )


def test_future_dated_ledger_rows_do_not_enter_historical_metric_or_trend(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard")
    session_id = session_ids["standard"]
    with engine.begin() as connection:
        _insert_extra_ledger_row(
            connection,
            session_id=session_id,
            transaction_type="salary_income",
            direction="income",
            amount_vnd=999_000_000,
            transaction_date=date(2026, 11, 29),
            category="salary",
            label="After snapshot cutoff",
        )

    result = query_metric(
        engine,
        session_id,
        "total_income",
        {},
        "2026-11-01:2026-11-30",
        source="ledger",
        group_by="month",
    )
    assert result.value == 0
    assert [(group.key, group.value) for group in result.groups] == [("2026-11", 0)]
