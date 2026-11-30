"""Provider-neutral, read-only adapter tools backed by authenticated context."""

from datetime import UTC, date, datetime

import pytest
from fintwin.agent.read_tools import (
    InvalidReadToolArguments,
    ProfileCompletenessReadResult,
    ProfilePreferencesReadResult,
    ReadToolRegistry,
    StaleReadSnapshot,
    UnknownReadToolError,
    bind_authenticated_read_context,
)
from fintwin.db_schema import financial_snapshots, metadata, sessions
from fintwin.seed import SEED_VERSION, seed_demo_session
from sqlalchemy import create_engine, update


def _seeded_engine(tmp_path, *profiles):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'read-tools.db'}")
    metadata.create_all(engine)
    snapshots = {}
    with engine.begin() as connection:
        for profile in profiles:
            session_id = f"read-tools-{profile}"
            snapshot_id = f"snapshot-{profile}"
            seeded = seed_demo_session(
                connection,
                session_id=session_id,
                snapshot_id=snapshot_id,
                profile_id=profile,
            )
            snapshots[session_id] = seeded.snapshot_id
    return engine, snapshots


def _registry(connection, session_id, snapshot_id):
    context = bind_authenticated_read_context(
        connection,
        authenticated_session_id=session_id,
        expected_snapshot_id=snapshot_id,
    )
    return ReadToolRegistry(context)


def test_profile_tool_returns_snapshot_and_typed_goal_descriptors_without_raw_items(tmp_path):
    engine, snapshots = _seeded_engine(tmp_path, "standard")
    session_id = "read-tools-standard"
    with engine.connect() as connection:
        registry = _registry(connection, session_id, snapshots[session_id])
        profile = registry.execute(ReadToolRegistry.PROFILE, {})

    assert profile.snapshot_id == snapshots[session_id]
    assert profile.as_of == date(2026, 11, 28)
    assert profile.balance_vnd == 35_000_000
    assert profile.reserve_vnd == 15_000_000
    assert not hasattr(profile, "items")
    assert not hasattr(profile, "session_id")
    assert len(profile.goals) == 1
    assert profile.goals[0].name == "demo emergency top-up"
    assert profile.goals[0].target_vnd == 20_000_000
    assert profile.goals[0].deadline == date(2027, 11, 28)


def test_metric_tool_requires_explicit_source_and_returns_aggregate_provenance(tmp_path):
    engine, snapshots = _seeded_engine(tmp_path, "standard")
    session_id = "read-tools-standard"
    period = "2026-10-01:2026-10-31"
    with engine.connect() as connection:
        registry = _registry(connection, session_id, snapshots[session_id])
        result = registry.execute(
            ReadToolRegistry.METRIC,
            {
                "metric": "actual_expense",
                "source": "ledger",
                "period": period,
            },
        )
        with pytest.raises(InvalidReadToolArguments):
            registry.execute(
                ReadToolRegistry.METRIC,
                {"metric": "actual_expense", "period": period},
            )

    assert result.snapshot_id == snapshots[session_id]
    assert result.metric == "actual_expense"
    assert result.value == 18_000_000
    assert type(result.value) is int
    assert result.metric_version == "v1"
    assert result.source == "ledger"
    assert result.basis == "synthetic"
    assert result.seed_version == SEED_VERSION
    assert result.filters == ()
    assert result.history_scope == "seed_only"
    assert not hasattr(result, "session_id")
    assert not hasattr(result, "transactions")

    with engine.connect() as connection:
        registry = _registry(connection, session_id, snapshots[session_id])
        filtered = registry.execute(
            ReadToolRegistry.METRIC,
            {
                "metric": "actual_expense",
                "source": "ledger",
                "period": period,
                "filters": {"category": "food"},
            },
        )
        grouped_income = registry.execute(
            ReadToolRegistry.METRIC,
            {
                "metric": "total_income",
                "source": "ledger",
                "period": period,
                "group_by": "month",
            },
        )

    assert filtered.filters == (("category", "food"),)
    assert filtered.metric == "actual_expense"
    assert grouped_income.metric == "total_income"
    assert grouped_income.group_by == "month"
    assert grouped_income.groups is not None
    assert sum(row.value for row in grouped_income.groups) == grouped_income.value


def test_completeness_and_preferences_are_typed_to_the_current_profile(tmp_path):
    engine, snapshots = _seeded_engine(tmp_path, "standard")
    session_id = "read-tools-standard"
    with engine.connect() as connection:
        registry = _registry(connection, session_id, snapshots[session_id])
        profile = registry.execute(ReadToolRegistry.PROFILE, {})
        incomplete = registry.execute(
            ReadToolRegistry.COMPLETENESS,
            {"task": "goal_planning"},
        )
        complete = registry.execute(
            ReadToolRegistry.COMPLETENESS,
            {
                "task": "goal_planning",
                "goal_id": profile.goals[0].goal_id,
                "horizon_date": "2027-11-28",
            },
        )
        preferences = registry.execute(ReadToolRegistry.PREFERENCES, {})

    assert isinstance(incomplete, ProfileCompletenessReadResult)
    assert incomplete.complete is False
    assert incomplete.missing_fields == ("goal", "horizon_date")
    assert incomplete.required_horizon_date == date(2027, 11, 28)
    assert isinstance(complete, ProfileCompletenessReadResult)
    assert complete.complete is True
    assert complete.missing_fields == ()
    assert complete.blocking_issues == ()
    assert isinstance(preferences, ProfilePreferencesReadResult)
    assert preferences.snapshot_id == snapshots[session_id]
    assert preferences.declared.source == "current_snapshot"
    assert preferences.declared.reserve_floor_vnd == profile.reserve_vnd
    assert preferences.declared.goals[0].goal_id == profile.goals[0].goal_id
    assert preferences.confirmed_choices.confirmed_signal_count == 0
    assert preferences.confirmed_choices.priority_hint == {}

    with engine.connect() as connection:
        registry = _registry(connection, session_id, snapshots[session_id])
        with pytest.raises(InvalidReadToolArguments, match="goal_id is not in"):
            registry.execute(
                ReadToolRegistry.COMPLETENESS,
                {
                    "task": "goal_planning",
                    "goal_id": "another-session-goal",
                    "horizon_date": "2027-11-28",
                },
            )


def test_metric_session_is_bound_and_ledger_results_do_not_mix_sessions(tmp_path):
    engine, snapshots = _seeded_engine(tmp_path, "standard", "tight_budget")
    standard_session = "read-tools-standard"
    tight_session = "read-tools-tight_budget"
    period = "2026-10-01:2026-10-31"
    with engine.connect() as connection:
        registry = _registry(connection, standard_session, snapshots[standard_session])
        standard = registry.execute(
            ReadToolRegistry.METRIC,
            {"metric": "actual_expense", "source": "ledger", "period": period},
        )
        with pytest.raises(InvalidReadToolArguments):
            registry.execute(
                ReadToolRegistry.METRIC,
                {
                    "metric": "actual_expense",
                    "source": "ledger",
                    "period": period,
                    "session_id": tight_session,
                },
            )

        tight = _registry(connection, tight_session, snapshots[tight_session]).execute(
            ReadToolRegistry.METRIC,
            {"metric": "actual_expense", "source": "ledger", "period": period},
        )

    assert standard.value == 18_000_000
    assert tight.value == 11_000_000
    assert standard.value != tight.value


def test_monthly_forecast_is_compact_and_carries_synthetic_provenance(tmp_path):
    engine, snapshots = _seeded_engine(tmp_path, "standard")
    session_id = "read-tools-standard"
    with engine.connect() as connection:
        registry = _registry(connection, session_id, snapshots[session_id])
        forecast = registry.execute(ReadToolRegistry.MONTHLY_FORECAST, {})

    assert forecast.snapshot_id == snapshots[session_id]
    assert forecast.forecast_month == "2026-11"
    assert forecast.predicted_net_vnd == (
        forecast.predicted_income_vnd - forecast.predicted_expense_vnd
    )
    assert all(
        type(amount) is int
        for amount in (
            forecast.predicted_income_vnd,
            forecast.predicted_expense_vnd,
            forecast.predicted_cash_outflow_vnd,
            forecast.predicted_net_vnd,
        )
    )
    assert forecast.provenance.source == "ledger"
    assert forecast.provenance.source_table == "ledger_transactions"
    assert forecast.provenance.basis == "synthetic"
    assert forecast.provenance.seed_version == SEED_VERSION
    assert forecast.provenance.ledger_snapshot_id == snapshots[session_id]
    assert forecast.provenance.model_version == "rolling_median_3m_v2"
    assert forecast.provenance.history_scope == "seed_only"
    assert forecast.provenance.method == "median_last_3_complete_months"
    assert forecast.provenance.training_months == ("2026-08", "2026-09", "2026-10")
    assert forecast.provenance.cutoff == date(2026, 10, 31)
    assert forecast.provenance.horizon_start == date(2026, 11, 1)
    assert forecast.provenance.horizon_end == date(2026, 11, 30)
    assert forecast.provenance.coverage_start == date(2025, 11, 1)
    assert forecast.provenance.coverage_end == date(2026, 10, 31)
    assert forecast.provenance.complete_month_count == 12
    assert forecast.provenance.backtest_fold_count == 9
    assert forecast.provenance.holdout.fold_count == 3
    assert forecast.provenance.history_cutoff_date == date(2026, 10, 31)
    assert not hasattr(forecast, "backtest")
    assert not hasattr(forecast, "transactions")


def test_tool_schemas_reject_ids_extra_fields_and_write_tools(tmp_path):
    engine, snapshots = _seeded_engine(tmp_path, "standard")
    session_id = "read-tools-standard"
    with engine.connect() as connection:
        registry = _registry(connection, session_id, snapshots[session_id])
        assert registry.tool_names == (
            ReadToolRegistry.PROFILE,
            ReadToolRegistry.COMPLETENESS,
            ReadToolRegistry.PREFERENCES,
            ReadToolRegistry.METRIC,
            ReadToolRegistry.MONTHLY_FORECAST,
        )
        with pytest.raises(InvalidReadToolArguments):
            registry.execute(
                ReadToolRegistry.PROFILE,
                {"snapshot_id": snapshots[session_id]},
            )
        with pytest.raises(InvalidReadToolArguments):
            registry.execute(ReadToolRegistry.PROFILE, {"include_goals": True})
        with pytest.raises(InvalidReadToolArguments):
            registry.execute(ReadToolRegistry.MONTHLY_FORECAST, {"period": "current_month"})
        with pytest.raises(UnknownReadToolError):
            registry.execute("plan.confirm", {})
        with pytest.raises(UnknownReadToolError):
            registry.execute("ledger.read_raw", {})


def test_stale_context_is_rejected_at_bind_and_again_at_execution(tmp_path):
    engine, snapshots = _seeded_engine(tmp_path, "standard")
    session_id = "read-tools-standard"
    with engine.begin() as connection:
        with pytest.raises(StaleReadSnapshot):
            bind_authenticated_read_context(
                connection,
                authenticated_session_id=session_id,
                expected_snapshot_id="client-supplied-stale-snapshot",
            )

        registry = _registry(connection, session_id, snapshots[session_id])
        now = datetime.now(UTC)
        connection.execute(
            financial_snapshots.insert().values(
                id="new-current-snapshot",
                session_id=session_id,
                version=2,
                as_of_date=date(2026, 11, 29),
                balance_vnd=1_000_000,
                reserve_vnd=0,
                created_at=now,
            )
        )
        connection.execute(
            update(sessions)
            .where(sessions.c.id == session_id)
            .values(current_snapshot_id="new-current-snapshot", version=2)
        )
        with pytest.raises(StaleReadSnapshot):
            registry.execute(ReadToolRegistry.PROFILE, {})
