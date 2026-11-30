"""Offline daily expense baseline checks on chronological synthetic ledger history."""

from datetime import date, timedelta
from uuid import uuid4

import pytest
from fintwin.db_schema import (
    demo_datasets,
    ledger_transaction_semantics,
    ledger_transactions,
    metadata,
)
from fintwin.seed import SEED_VERSION, seed_demo_session
from fintwin.semantic.daily_baselines import (
    DailyDatasetNotFound,
    DailyHistoryTooShort,
    evaluate_daily_expense_baselines,
)
from sqlalchemy import create_engine, delete, select, update


def _engine_with_profile(tmp_path, profile_id="variable_income"):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'daily-baselines.db'}")
    metadata.create_all(engine)
    session_id, snapshot_id = str(uuid4()), str(uuid4())
    with engine.begin() as connection:
        seed_demo_session(
            connection,
            session_id=session_id,
            snapshot_id=snapshot_id,
            profile_id=profile_id,
        )
    return engine, session_id


def _remove_expenses_on_days(connection, session_id, days):
    transaction_ids = connection.execute(
        select(ledger_transactions.c.id).where(
            ledger_transactions.c.session_id == session_id,
            ledger_transactions.c.direction == "expense",
            ledger_transactions.c.transaction_date.in_(days),
        )
    ).scalars().all()
    if not transaction_ids:
        return 0
    connection.execute(
        delete(ledger_transaction_semantics).where(
            ledger_transaction_semantics.c.transaction_id.in_(transaction_ids)
        )
    )
    connection.execute(
        delete(ledger_transactions).where(ledger_transactions.c.id.in_(transaction_ids))
    )
    return len(transaction_ids)


def test_variable_income_daily_holdout_is_chronological_and_has_provenance(tmp_path):
    engine, session_id = _engine_with_profile(tmp_path)

    report = evaluate_daily_expense_baselines(engine, session_id)

    assert report.profile_archetype == "variable_income"
    assert report.basis == "synthetic"
    assert report.seed_version == SEED_VERSION
    assert report.history_start == date(2025, 11, 1)
    assert report.history_end == date(2026, 10, 31)
    assert report.history_day_count == 365
    assert report.development_cutoff_date == date(2026, 10, 3)
    assert report.holdout_start == date(2026, 10, 4)
    assert report.holdout_end == date(2026, 10, 31)
    assert report.holdout_day_count == 28
    assert report.last_value.actual_expense_total_vnd == (
        report.seasonal_naive_7d.actual_expense_total_vnd
    )
    assert report.last_value.absolute_error_vnd >= 0
    assert report.seasonal_naive_7d.absolute_error_vnd >= 0
    assert report.last_value.mae_vnd == (13_451_688 + 14) // 28
    assert report.seasonal_naive_7d.mae_vnd == (16_039_758 + 14) // 28
    assert report.last_value.actual_expense_total_vnd == 11_586_235
    assert report.last_value.absolute_error_vnd == 13_451_688
    assert report.seasonal_naive_7d.absolute_error_vnd == 16_039_758
    assert report.last_value.wape_ratio == pytest.approx(13_451_688 / 11_586_235)
    assert report.seasonal_naive_7d.wape_ratio == pytest.approx(16_039_758 / 11_586_235)
    assert report.seasonal_naive_7d.mae_vnd > report.last_value.mae_vnd
    engine.dispose()


def test_daily_series_keeps_zero_expense_days_in_the_fixed_holdout(tmp_path):
    engine, session_id = _engine_with_profile(tmp_path, "standard")
    target_zero_days = [date(2026, 10, 15), date(2026, 10, 23)]
    with engine.begin() as connection:
        deleted_count = _remove_expenses_on_days(connection, session_id, target_zero_days)

    report = evaluate_daily_expense_baselines(engine, session_id)

    assert deleted_count > 0
    assert report.holdout_day_count == 28
    assert report.zero_expense_day_count == len(target_zero_days)
    assert report.holdout_start == date(2026, 10, 4)
    engine.dispose()


def test_wape_is_none_when_holdout_has_no_actual_expenses(tmp_path):
    engine, session_id = _engine_with_profile(tmp_path)
    holdout_days = [date(2026, 10, 4) + timedelta(days=offset) for offset in range(28)]
    with engine.begin() as connection:
        deleted_count = _remove_expenses_on_days(connection, session_id, holdout_days)

    report = evaluate_daily_expense_baselines(engine, session_id)

    assert deleted_count > 0
    assert report.last_value.actual_expense_total_vnd == 0
    assert report.seasonal_naive_7d.actual_expense_total_vnd == 0
    assert report.last_value.wape_ratio is None
    assert report.seasonal_naive_7d.wape_ratio is None
    assert report.zero_expense_day_count >= report.holdout_day_count
    engine.dispose()


def test_daily_evaluation_fails_clearly_without_dataset_or_enough_history(tmp_path):
    engine, session_id = _engine_with_profile(tmp_path)

    with pytest.raises(DailyDatasetNotFound, match="not available"):
        evaluate_daily_expense_baselines(engine, str(uuid4()))

    with engine.begin() as connection:
        connection.execute(
            update(demo_datasets)
            .where(demo_datasets.c.session_id == session_id)
            .values(history_start=date(2026, 10, 1), history_end=date(2026, 10, 30))
        )
    with pytest.raises(DailyHistoryTooShort, match="at least 35 complete days"):
        evaluate_daily_expense_baselines(engine, session_id)
    engine.dispose()
