"""Offline daily expense baseline comparison for synthetic ledger data.

This module is evaluation-only. It exposes no route and does not tune a model
or write an artifact. A trusted backend caller supplies the session ID; the
query resolves only that session's demo dataset and complete historical days.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import Engine, case, func, select
from sqlalchemy.engine import Connection

from ..db_schema import (
    canonical_transaction_type_expression,
    demo_datasets,
    ledger_extended_transaction_semantics,
    ledger_transaction_semantics,
    ledger_transactions,
)

DAILY_HOLDOUT_DAYS = 28
SEASONAL_LAG_DAYS = 7
MIN_HISTORY_DAYS = DAILY_HOLDOUT_DAYS + SEASONAL_LAG_DAYS


class DailyBaselineError(ValueError):
    """Base error for an unavailable or invalid daily evaluation input."""


class DailyDatasetNotFound(DailyBaselineError):
    """The trusted session has no synthetic dataset to evaluate."""


class DailyHistoryTooShort(DailyBaselineError):
    """The dataset cannot provide lagged predictions for the fixed holdout."""


@dataclass(frozen=True)
class DailyBaselineMetrics:
    absolute_error_vnd: int
    actual_expense_total_vnd: int
    mae_vnd: int
    wape_ratio: float | None


@dataclass(frozen=True)
class DailyBaselineEvaluation:
    session_id: str
    dataset_id: str
    profile_archetype: str
    basis: str
    seed_version: str
    history_start: date
    history_end: date
    development_cutoff_date: date
    holdout_start: date
    holdout_end: date
    history_day_count: int
    zero_expense_day_count: int
    holdout_day_count: int
    last_value: DailyBaselineMetrics
    seasonal_naive_7d: DailyBaselineMetrics


def evaluate_daily_expense_baselines(
    engine_or_connection: Engine | Connection,
    session_id: str,
) -> DailyBaselineEvaluation:
    """Compare 1-day Last Value and 7-day seasonal naive on the final 28 days.

    Both baselines are evaluated on identical chronological targets. For each
    one-day-ahead target, Last Value uses the previous day's actual and
    Seasonal Naive uses the actual from seven days earlier. Zero-expense days
    are retained in the daily series. `development_cutoff_date` is the final
    observation before the fixed 28-day holdout. Holdout actuals are never
    used for fitting or tuning; after each day occurs, it can serve as a lagged
    input for a later one-day-ahead prediction within the holdout.
    """
    if not isinstance(session_id, str) or not session_id.strip():
        raise DailyBaselineError("session_id must be a non-empty trusted backend value")

    def _run(connection: Connection) -> DailyBaselineEvaluation:
        return _evaluate(connection, session_id)

    if isinstance(engine_or_connection, Connection):
        return _run(engine_or_connection)
    with engine_or_connection.connect() as connection:
        return _run(connection)


def _evaluate(connection: Connection, session_id: str) -> DailyBaselineEvaluation:
    dataset = connection.execute(
        select(
            demo_datasets.c.id,
            demo_datasets.c.profile_key,
            demo_datasets.c.basis,
            demo_datasets.c.seed_version,
            demo_datasets.c.history_start,
            demo_datasets.c.history_end,
        ).where(demo_datasets.c.session_id == session_id)
    ).first()
    if dataset is None:
        raise DailyDatasetNotFound("daily history is not available for this session")

    daily_expenses = connection.execute(
        select(
            ledger_transactions.c.transaction_date,
            func.sum(
                case(
                    (canonical_transaction_type_expression() == "expense", ledger_transactions.c.amount_vnd),
                    (canonical_transaction_type_expression() == "refund", -ledger_transactions.c.amount_vnd),
                    else_=0,
                )
            ).label("expense_vnd"),
        )
        .select_from(
            ledger_transactions.outerjoin(
                ledger_transaction_semantics,
                ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
            ).outerjoin(
                ledger_extended_transaction_semantics,
                ledger_extended_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
            )
        )
        .where(
            ledger_transactions.c.session_id == session_id,
            ledger_transactions.c.dataset_id == dataset.id,
            ledger_transactions.c.transaction_date >= dataset.history_start,
            ledger_transactions.c.transaction_date <= dataset.history_end,
            canonical_transaction_type_expression().in_(("expense", "refund")),
        )
        .group_by(ledger_transactions.c.transaction_date)
        .order_by(ledger_transactions.c.transaction_date)
    ).all()

    totals_by_day = {row.transaction_date: int(row.expense_vnd) for row in daily_expenses}
    history_dates = _inclusive_dates(dataset.history_start, dataset.history_end)
    if len(history_dates) < MIN_HISTORY_DAYS:
        raise DailyHistoryTooShort(
            f"daily baselines need at least {MIN_HISTORY_DAYS} complete days "
            f"for a {DAILY_HOLDOUT_DAYS}-day holdout and {SEASONAL_LAG_DAYS}-day lag; "
            f"dataset has {len(history_dates)}"
        )

    actual_by_day = [totals_by_day.get(day, 0) for day in history_dates]
    holdout_index = len(history_dates) - DAILY_HOLDOUT_DAYS
    cutoff_index = holdout_index - 1
    cutoff_date = history_dates[cutoff_index]
    holdout_actuals = actual_by_day[holdout_index:]
    last_value_predictions = [actual_by_day[index - 1] for index in range(holdout_index, len(actual_by_day))]
    seasonal_predictions = [
        actual_by_day[index - SEASONAL_LAG_DAYS]
        for index in range(holdout_index, len(actual_by_day))
    ]
    actual_total = sum(holdout_actuals)

    return DailyBaselineEvaluation(
        session_id=session_id,
        dataset_id=dataset.id,
        profile_archetype=dataset.profile_key,
        basis=dataset.basis,
        seed_version=dataset.seed_version,
        history_start=history_dates[0],
        history_end=history_dates[-1],
        development_cutoff_date=cutoff_date,
        holdout_start=history_dates[holdout_index],
        holdout_end=history_dates[-1],
        history_day_count=len(history_dates),
        zero_expense_day_count=sum(amount == 0 for amount in actual_by_day),
        holdout_day_count=len(holdout_actuals),
        last_value=_metrics(last_value_predictions, holdout_actuals, actual_total),
        seasonal_naive_7d=_metrics(seasonal_predictions, holdout_actuals, actual_total),
    )


def _metrics(
    predictions: list[int], actuals: list[int], actual_total: int
) -> DailyBaselineMetrics:
    absolute_error = sum(abs(prediction - actual) for prediction, actual in zip(predictions, actuals, strict=True))
    count = len(actuals)
    return DailyBaselineMetrics(
        absolute_error_vnd=absolute_error,
        actual_expense_total_vnd=actual_total,
        # Keep VND integer-valued; round half up like the monthly baseline.
        mae_vnd=(absolute_error + count // 2) // count,
        wape_ratio=absolute_error / actual_total if actual_total else None,
    )


def _inclusive_dates(start: date, end: date) -> list[date]:
    if start > end:
        return []
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
