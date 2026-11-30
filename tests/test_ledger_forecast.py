"""Behavioral checks for the synthetic ledger baseline and its backtest."""

from calendar import monthrange
from dataclasses import asdict
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from fintwin.db_schema import (
    bill_split_drafts,
    cashflow_items,
    demo_datasets,
    ledger_bill_splits,
    ledger_receivables,
    ledger_transactions,
    metadata,
)
from fintwin.ledger_forecast import (
    InsufficientLedgerHistoryError,
    LedgerDatasetNotFoundError,
    evaluate_ledger_baselines,
    forecast_ledger,
)
from fintwin.seed import seed_demo_session
from fintwin.semantic.registry import query_metric
from sqlalchemy import create_engine, delete, insert, select, update
from sqlalchemy.engine import Engine


@pytest.fixture
def seeded_ledger(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'ledger-forecast.db'}")
    metadata.create_all(engine)
    session_id, snapshot_id = str(uuid4()), str(uuid4())
    with engine.begin() as connection:
        seed_demo_session(
            connection,
            session_id=session_id,
            snapshot_id=snapshot_id,
            profile_id="steady_salary",
            now=datetime(2026, 11, 28, tzinfo=UTC),
        )
    yield engine, session_id
    engine.dispose()


def _month_offset(month_start, offset):
    month_index = month_start.year * 12 + month_start.month - 1 + offset
    return month_start.replace(
        year=month_index // 12,
        month=month_index % 12 + 1,
        day=1,
    )


def _replace_monthly_totals(
    engine: Engine,
    session_id: str,
    incomes: list[int],
    expenses: list[int],
) -> list[str]:
    assert len(incomes) == len(expenses)
    with engine.begin() as connection:
        dataset = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == session_id)
        ).mappings().one()
        connection.execute(
            delete(ledger_transactions).where(
                ledger_transactions.c.session_id == session_id,
                ledger_transactions.c.dataset_id == dataset["id"],
            )
        )
        months = []
        for index, (income, expense) in enumerate(zip(incomes, expenses, strict=True)):
            month = _month_offset(dataset["history_start"], index)
            months.append(month.strftime("%Y-%m"))
            for direction, amount, category in (
                ("income", income, "salary"),
                ("expense", expense, "housing"),
            ):
                if amount == 0:
                    continue
                connection.execute(
                    insert(ledger_transactions).values(
                        id=str(uuid4()),
                        session_id=session_id,
                        dataset_id=dataset["id"],
                        row_key=f"fixture-{index}-{direction}",
                        transaction_date=month.replace(day=1),
                        direction=direction,
                        amount_vnd=amount,
                        category=category,
                        label=f"fixture {direction}",
                    )
                )
    return months


def _linear_totals() -> tuple[list[int], list[int]]:
    return ([1_000 + 100 * index for index in range(12)], [500 + 25 * index for index in range(12)])


def test_forecast_uses_integer_medians_of_the_last_three_complete_months(seeded_ledger):
    engine, session_id = seeded_ledger
    incomes = [1_000 + 100 * index for index in range(12)]
    expenses = [500 + 10 * index for index in range(12)]
    incomes[-3:] = [2_500, 3_100, 1_800]
    expenses[-3:] = [500, 900, 700]
    months = _replace_monthly_totals(engine, session_id, incomes, expenses)

    with engine.connect() as connection:
        result = forecast_ledger(connection, session_id)

    assert result.forecast_month == "2026-11"
    assert result.predicted_income_vnd == 2_500
    assert result.predicted_expense_vnd == 700
    assert result.predicted_net_vnd == 1_800
    assert result.basis == "synthetic"
    assert result.seed_version == "demo-ledger-v2"
    assert months[-1] == "2026-10"
    assert result.artifact.source == "ledger"
    assert result.artifact.source_table == "ledger_transactions"
    assert result.artifact.model_version == "rolling_median_3m_v2"
    assert result.artifact.history_scope == "seed_only"
    assert result.predicted_cash_outflow_vnd == 700
    assert result.artifact.cutoff == date(2026, 10, 31)
    assert result.artifact.horizon_start == date(2026, 11, 1)
    assert result.artifact.horizon_end == date(2026, 11, 30)
    assert result.artifact.coverage_start == date(2025, 11, 1)
    assert result.artifact.coverage_end == date(2026, 10, 31)
    assert result.artifact.complete_month_count == 12
    assert result.artifact.training_months == ("2026-08", "2026-09", "2026-10")
    assert result.artifact.backtest_fold_count == 9
    assert result.artifact.holdout.fold_count == 3


def test_forecast_personal_expense_matches_semantic_bill_share_without_changing_gross_outflow(
    seeded_ledger,
):
    engine, session_id = seeded_ledger
    incomes = [1_000 + 100 * index for index in range(12)]
    expenses = [500 + 10 * index for index in range(12)]
    expenses[-3:] = [500, 900, 700]
    months = _replace_monthly_totals(engine, session_id, incomes, expenses)
    before = forecast_ledger(engine, session_id)
    assert before.predicted_expense_vnd == 700
    assert before.predicted_cash_outflow_vnd == 700

    bill_draft_id = str(uuid4())
    receivable_id = str(uuid4())
    source_row_key = "fixture-10-expense"  # September is the median of Aug/Sep/Oct.
    with engine.begin() as connection:
        dataset = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == session_id)
        ).mappings().one()
        connection.execute(
            bill_split_drafts.insert().values(
                id=bill_draft_id,
                session_id=session_id,
                dataset_id=dataset["id"],
                source_row_key=source_row_key,
                base_snapshot_id=dataset["snapshot_id"],
                base_version=1,
                result_json={},
                status="committed",
                expires_at=datetime(2027, 1, 1, tzinfo=UTC),
            )
        )
        connection.execute(
            ledger_receivables.insert().values(
                id=receivable_id,
                session_id=session_id,
                dataset_id=dataset["id"],
                paid_on_behalf_row_key=source_row_key,
                amount_vnd=800,
            )
        )
        connection.execute(
            ledger_bill_splits.insert().values(
                bill_draft_id=bill_draft_id,
                session_id=session_id,
                dataset_id=dataset["id"],
                source_row_key=source_row_key,
                receivable_id=receivable_id,
                total_vnd=900,
                payer_share_vnd=100,
                receivable_vnd=800,
                allocations_json={},
            )
        )

    personal_expenses = []
    for month in months[-3:]:
        start = date.fromisoformat(f"{month}-01")
        end = date(start.year, start.month, monthrange(start.year, start.month)[1])
        result = query_metric(
            engine,
            session_id,
            "actual_expense",
            {},
            f"{start.isoformat()}:{end.isoformat()}",
            source="ledger",
        )
        personal_expenses.append(result.value)

    after = forecast_ledger(engine, session_id)
    assert personal_expenses == [500, 100, 700]
    assert after.predicted_expense_vnd == sorted(personal_expenses)[1] == 500
    assert after.predicted_cash_outflow_vnd == before.predicted_cash_outflow_vnd == 700
    assert after.artifact.source_table == "ledger_transactions"
    assert after.artifact.history_scope == "seed_only"


def test_walk_forward_uses_only_three_prior_months_and_reports_hand_checked_mae(seeded_ledger):
    engine, session_id = seeded_ledger
    incomes, expenses = _linear_totals()
    months = _replace_monthly_totals(engine, session_id, incomes, expenses)

    result = forecast_ledger(engine, session_id)
    report = result.backtest

    assert report.fold_count == 9
    assert (report.mae_income_vnd, report.mae_expense_vnd, report.mae_net_vnd) == (
        200,
        50,
        150,
    )
    assert len(report.folds) == 9
    for index, fold in enumerate(report.folds, start=3):
        assert fold.forecast_month == months[index]
        assert fold.training_months == tuple(months[index - 3 : index])
        assert fold.predicted_income_vnd == incomes[index - 2]
        assert fold.predicted_expense_vnd == expenses[index - 2]
        assert fold.actual_income_vnd == incomes[index]
        assert fold.actual_expense_vnd == expenses[index]
        assert fold.absolute_error_income_vnd == 200
        assert fold.absolute_error_expense_vnd == 50
        assert fold.absolute_error_net_vnd == 150

    assert [fold.split for fold in report.folds] == [
        "development",
        "development",
        "development",
        "development",
        "development",
        "development",
        "holdout",
        "holdout",
        "holdout",
    ]
    assert report.holdout.fold_count == 3
    assert (report.holdout.mae_income_vnd, report.holdout.mae_expense_vnd) == (200, 50)
    assert report.holdout.mae_net_vnd == 150

    evaluation = evaluate_ledger_baselines(engine, session_id)
    assert len(evaluation.folds) == 9
    assert evaluation.overall.fold_count == 9
    assert evaluation.holdout.fold_count == 3
    assert [fold.forecast_month for fold in evaluation.folds] == [
        fold.forecast_month for fold in report.folds
    ]
    assert [fold.split for fold in evaluation.folds] == [fold.split for fold in report.folds]
    for evaluation_fold, rolling_fold in zip(evaluation.folds, report.folds, strict=True):
        assert evaluation_fold.rolling_median_training_months == rolling_fold.training_months
        assert evaluation_fold.last_value_training_month < evaluation_fold.forecast_month
        assert evaluation_fold.last_value.predicted_income_vnd == rolling_fold.actual_income_vnd - 100
        assert evaluation_fold.last_value.predicted_expense_vnd == rolling_fold.actual_expense_vnd - 25

    assert (
        evaluation.overall.last_value.mae_income_vnd,
        evaluation.overall.last_value.mae_expense_vnd,
        evaluation.overall.last_value.mae_net_vnd,
    ) == (100, 25, 75)
    assert (
        evaluation.overall.rolling_median.mae_income_vnd,
        evaluation.overall.rolling_median.mae_expense_vnd,
        evaluation.overall.rolling_median.mae_net_vnd,
    ) == (200, 50, 150)
    assert evaluation.overall.last_value.wape_income_ratio == pytest.approx(900 / 15_300)
    assert evaluation.overall.last_value.wape_expense_ratio == pytest.approx(225 / 6_075)
    assert evaluation.overall.last_value.wape_net_ratio == pytest.approx(675 / 9_225)
    assert evaluation.overall.rolling_median.wape_income_ratio == pytest.approx(1_800 / 15_300)
    assert evaluation.overall.rolling_median.wape_expense_ratio == pytest.approx(450 / 6_075)
    assert evaluation.overall.rolling_median.wape_net_ratio == pytest.approx(1_350 / 9_225)
    assert evaluation.overall.rolling_median_skill_vs_last_value_income == pytest.approx(-1)
    assert evaluation.overall.rolling_median_skill_vs_last_value_expense == pytest.approx(-1)
    assert evaluation.overall.rolling_median_skill_vs_last_value_net == pytest.approx(-1)


def test_zero_denominators_return_none_and_skill_uses_unrounded_error_totals(seeded_ledger):
    engine, session_id = seeded_ledger
    _replace_monthly_totals(engine, session_id, [0] * 11 + [1], [0] * 12)

    evaluation = evaluate_ledger_baselines(engine, session_id)
    assert evaluation.holdout.last_value.mae_income_vnd == 0
    assert evaluation.holdout.last_value.wape_income_ratio == pytest.approx(1.0)
    assert evaluation.holdout.last_value.wape_expense_ratio is None
    assert evaluation.holdout.last_value.wape_net_ratio == pytest.approx(1.0)
    assert evaluation.holdout.rolling_median.wape_income_ratio == pytest.approx(1.0)
    assert evaluation.holdout.rolling_median.wape_expense_ratio is None
    assert evaluation.holdout.rolling_median.wape_net_ratio == pytest.approx(1.0)
    assert evaluation.holdout.rolling_median_skill_vs_last_value_income == pytest.approx(0.0)
    assert evaluation.holdout.rolling_median_skill_vs_last_value_expense is None
    assert evaluation.holdout.rolling_median_skill_vs_last_value_net == pytest.approx(0.0)

    _replace_monthly_totals(engine, session_id, [0] * 12, [0] * 12)
    all_zero = evaluate_ledger_baselines(engine, session_id)
    for metrics in (all_zero.overall, all_zero.holdout):
        assert metrics.last_value.wape_income_ratio is None
        assert metrics.last_value.wape_expense_ratio is None
        assert metrics.last_value.wape_net_ratio is None
        assert metrics.rolling_median.wape_income_ratio is None
        assert metrics.rolling_median.wape_expense_ratio is None
        assert metrics.rolling_median.wape_net_ratio is None
        assert metrics.rolling_median_skill_vs_last_value_income is None
        assert metrics.rolling_median_skill_vs_last_value_expense is None
        assert metrics.rolling_median_skill_vs_last_value_net is None


def test_forecast_api_serialized_result_shape_remains_unchanged(seeded_ledger):
    engine, session_id = seeded_ledger
    response = asdict(forecast_ledger(engine, session_id))

    assert set(response) == {
        "forecast_month",
        "predicted_income_vnd",
        "predicted_expense_vnd",
        "predicted_cash_outflow_vnd",
        "predicted_net_vnd",
        "basis",
        "seed_version",
        "backtest",
        "artifact",
    }
    assert response["artifact"]["model_version"] == "rolling_median_3m_v2"
    assert response["artifact"]["history_scope"] == "seed_only"
    assert response["artifact"]["source_table"] == "ledger_transactions"
    assert set(response["backtest"]) == {
        "fold_count",
        "mae_income_vnd",
        "mae_expense_vnd",
        "mae_cash_outflow_vnd",
        "mae_net_vnd",
        "folds",
        "holdout",
    }


def test_partial_current_and_future_transactions_do_not_change_forecast(seeded_ledger):
    engine, session_id = seeded_ledger
    incomes, expenses = _linear_totals()
    _replace_monthly_totals(engine, session_id, incomes, expenses)
    before = forecast_ledger(engine, session_id)
    evaluation_before = evaluate_ledger_baselines(engine, session_id)

    with engine.begin() as connection:
        dataset = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == session_id)
        ).mappings().one()
        for index, transaction_date in enumerate(("2026-11-01", "2027-01-01")):
            connection.execute(
                insert(ledger_transactions).values(
                    id=str(uuid4()),
                    session_id=session_id,
                    dataset_id=dataset["id"],
                    row_key=f"after-history-{index}",
                    transaction_date=date.fromisoformat(transaction_date),
                    direction="income",
                    amount_vnd=999_999_999,
                    category="salary",
                    label="out of history fixture",
                )
            )

    assert forecast_ledger(engine, session_id) == before
    assert evaluate_ledger_baselines(engine, session_id) == evaluation_before


def test_forecast_reads_only_its_session_ledger_and_never_cashflow_items(seeded_ledger):
    engine, session_id = seeded_ledger
    incomes, expenses = _linear_totals()
    _replace_monthly_totals(engine, session_id, incomes, expenses)
    before = forecast_ledger(engine, session_id)
    evaluation_before = evaluate_ledger_baselines(engine, session_id)

    other_session_id, other_snapshot_id = str(uuid4()), str(uuid4())
    with engine.begin() as connection:
        seed_demo_session(
            connection,
            session_id=other_session_id,
            snapshot_id=other_snapshot_id,
            profile_id="variable_income",
            now=datetime(2026, 11, 28, tzinfo=UTC),
        )
    _replace_monthly_totals(engine, other_session_id, [999_999_999] * 12, [0] * 12)

    with engine.begin() as connection:
        snapshot_id = connection.execute(
            select(demo_datasets.c.snapshot_id).where(
                demo_datasets.c.session_id == session_id
            )
        ).scalar_one()
        connection.execute(
            update(cashflow_items)
            .where(cashflow_items.c.snapshot_id == snapshot_id)
            .values(amount_vnd=999_999_999)
        )

    assert forecast_ledger(engine, session_id) == before
    assert evaluate_ledger_baselines(engine, session_id) == evaluation_before


def test_missing_manifest_and_short_history_have_typed_errors(tmp_path, seeded_ledger):
    empty_engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'no-ledger.db'}")
    metadata.create_all(empty_engine)
    with pytest.raises(LedgerDatasetNotFoundError):
        forecast_ledger(empty_engine, str(uuid4()))
    with pytest.raises(LedgerDatasetNotFoundError):
        evaluate_ledger_baselines(empty_engine, str(uuid4()))
    empty_engine.dispose()

    engine, session_id = seeded_ledger
    with engine.begin() as connection:
        connection.execute(
            update(demo_datasets)
            .where(demo_datasets.c.session_id == session_id)
            .values(history_start=date(2026, 8, 1))
        )
    with pytest.raises(InsufficientLedgerHistoryError):
        forecast_ledger(engine, session_id)
    with pytest.raises(InsufficientLedgerHistoryError):
        evaluate_ledger_baselines(engine, session_id)
