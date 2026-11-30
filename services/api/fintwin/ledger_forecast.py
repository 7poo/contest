"""Synthetic monthly ledger baseline and walk-forward evidence (IL02/v0.5).

This module reads only the authenticated session's ``demo_datasets`` manifest
and ``ledger_transactions``. It never reads the declared ``cashflow_items``
projection and does not claim accuracy on real financial data. Each backtest
fold is a one-month-ahead prediction from only the three immediately preceding
complete months. The final three folds are marked and summarized as holdout.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from sqlalchemy import and_, select
from sqlalchemy.engine import Connection, Engine

from .db_schema import (
    canonical_transaction_type_expression,
    demo_datasets,
    ledger_bill_splits,
    ledger_extended_transaction_semantics,
    ledger_reconciliation_entries,
    ledger_transaction_semantics,
    ledger_transactions,
)
from .semantic.ledger_policy import (
    RECOGNIZED_INCOME_TYPES,
    gross_cash_outflow_contribution,
    personal_expense_contribution,
    recognized_income_contribution,
    reconciliation_metric_row,
)

_TRAINING_MONTHS = 3
_MAX_HISTORY_MONTHS = 12
_HOLDOUT_FOLDS = 3
LEDGER_FORECAST_MODEL_VERSION = "rolling_median_3m_v2"
LEDGER_FORECAST_SOURCE = "ledger"
LEDGER_FORECAST_SOURCE_TABLE = "ledger_transactions"
LEDGER_FORECAST_RECONCILIATION_SOURCE_TABLE = (
    "ledger_transactions+ledger_reconciliation_entries"
)


class LedgerForecastError(ValueError):
    """Base error for a typed-ledger forecast that cannot be produced."""


class LedgerDatasetNotFoundError(LedgerForecastError):
    """The authenticated session has no seeded synthetic ledger manifest."""


class InsufficientLedgerHistoryError(LedgerForecastError):
    """Fewer than four complete chronological ledger months are available."""


@dataclass(frozen=True)
class LedgerForecastFold:
    """Auditable one-month-ahead prediction using exactly three prior months."""

    forecast_month: str
    training_months: tuple[str, str, str]
    split: Literal["development", "holdout"]
    predicted_income_vnd: int
    actual_income_vnd: int
    absolute_error_income_vnd: int
    predicted_expense_vnd: int
    actual_expense_vnd: int
    absolute_error_expense_vnd: int
    predicted_cash_outflow_vnd: int
    actual_cash_outflow_vnd: int
    absolute_error_cash_outflow_vnd: int
    predicted_net_vnd: int
    actual_net_vnd: int
    absolute_error_net_vnd: int


@dataclass(frozen=True)
class LedgerBacktestMetrics:
    """Aggregate mean absolute errors rounded to the nearest whole VND."""

    fold_count: int
    mae_income_vnd: int
    mae_expense_vnd: int
    mae_cash_outflow_vnd: int
    mae_net_vnd: int


@dataclass(frozen=True)
class LedgerBacktestResult(LedgerBacktestMetrics):
    """All chronological fold evidence, with a separately reported holdout."""

    folds: tuple[LedgerForecastFold, ...]
    holdout: LedgerBacktestMetrics


@dataclass(frozen=True)
class LedgerForecastArtifact:
    """Immutable provenance envelope for one served synthetic baseline."""

    dataset_id: str
    snapshot_id: str
    source: Literal["ledger"]
    source_table: Literal[
        "ledger_transactions",
        "ledger_transactions+ledger_reconciliation_entries",
    ]
    history_scope: Literal["seed_only", "seed_plus_confirmed_reconciliation"]
    basis: Literal["synthetic"]
    seed_version: str
    model_version: str
    cutoff: date
    horizon_start: date
    horizon_end: date
    coverage_start: date
    coverage_end: date
    complete_month_count: int
    training_months: tuple[str, str, str]
    backtest_fold_count: int
    holdout: LedgerBacktestMetrics
    personal_expense_metric: Literal["actual_expense"]
    stress_outflow_metric: Literal["cash_outflow"]


@dataclass(frozen=True)
class LedgerForecastResult:
    """Next-complete-month baseline and synthetic walk-forward evidence."""

    forecast_month: str
    predicted_income_vnd: int
    predicted_expense_vnd: int
    predicted_cash_outflow_vnd: int
    predicted_net_vnd: int
    basis: Literal["synthetic"]
    seed_version: str
    backtest: LedgerBacktestResult
    artifact: LedgerForecastArtifact


@dataclass(frozen=True)
class LedgerMethodFold:
    """One method's prediction and errors for an evaluation target month."""

    predicted_income_vnd: int
    predicted_expense_vnd: int
    predicted_cash_outflow_vnd: int
    predicted_net_vnd: int
    actual_income_vnd: int
    actual_expense_vnd: int
    actual_cash_outflow_vnd: int
    actual_net_vnd: int
    absolute_error_income_vnd: int
    absolute_error_expense_vnd: int
    absolute_error_cash_outflow_vnd: int
    absolute_error_net_vnd: int


@dataclass(frozen=True)
class LedgerBaselineEvaluationFold:
    """Aligned Last Value and rolling-median predictions for one target month."""

    forecast_month: str
    split: Literal["development", "holdout"]
    last_value_training_month: str
    rolling_median_training_months: tuple[str, str, str]
    last_value: LedgerMethodFold
    rolling_median: LedgerMethodFold


@dataclass(frozen=True)
class LedgerMethodMetrics:
    """MAE in VND and WAPE as a ratio; WAPE is None for a zero denominator."""

    fold_count: int
    mae_income_vnd: int
    mae_expense_vnd: int
    mae_cash_outflow_vnd: int
    mae_net_vnd: int
    wape_income_ratio: float | None
    wape_expense_ratio: float | None
    wape_cash_outflow_ratio: float | None
    wape_net_ratio: float | None


@dataclass(frozen=True)
class LedgerBaselineComparisonMetrics:
    """Metrics for both methods and rolling-median skill over Last Value."""

    fold_count: int
    last_value: LedgerMethodMetrics
    rolling_median: LedgerMethodMetrics
    rolling_median_skill_vs_last_value_income: float | None
    rolling_median_skill_vs_last_value_expense: float | None
    rolling_median_skill_vs_last_value_cash_outflow: float | None
    rolling_median_skill_vs_last_value_net: float | None


@dataclass(frozen=True)
class LedgerBaselineEvaluation:
    """Offline walk-forward evidence; not included in the forecast API result."""

    folds: tuple[LedgerBaselineEvaluationFold, ...]
    overall: LedgerBaselineComparisonMetrics
    holdout: LedgerBaselineComparisonMetrics


@dataclass(frozen=True)
class _MonthlyTotals:
    income_vnd: int = 0
    expense_vnd: int = 0
    cash_adjustment_vnd: int = 0
    cash_outflow_vnd: int = 0

    @property
    def net_cashflow_vnd(self) -> int:
        return self.income_vnd - self.expense_vnd + self.cash_adjustment_vnd


@dataclass(frozen=True)
class _LedgerHistory:
    dataset_id: str
    snapshot_id: str
    basis: Literal["synthetic"]
    seed_version: str
    history_start: date
    history_end: date
    as_of_date: date
    history_scope: Literal["seed_only", "seed_plus_confirmed_reconciliation"]
    month_starts: list[date]
    totals: dict[date, _MonthlyTotals]


def _month_start(value: date) -> date:
    return value.replace(day=1)


def _next_month(value: date) -> date:
    if value.month == 12:
        return date(value.year + 1, 1, 1)
    return date(value.year, value.month + 1, 1)


def _complete_months(history_start: date, history_end: date, as_of_date: date) -> list[date]:
    """Return fully covered calendar months strictly before the snapshot date."""
    effective_end = min(history_end, as_of_date - timedelta(days=1))
    if effective_end < history_start:
        return []

    months: list[date] = []
    cursor = _month_start(history_start)
    while cursor <= effective_end:
        month_end = date(cursor.year, cursor.month, calendar.monthrange(cursor.year, cursor.month)[1])
        if cursor >= history_start and month_end <= effective_end and month_end < as_of_date:
            months.append(cursor)
        cursor = _next_month(cursor)
    return months[-_MAX_HISTORY_MONTHS:]


def _median_three(values: tuple[int, int, int]) -> int:
    return sorted(values)[1]


def _rounded_mae(folds: tuple[LedgerForecastFold, ...], field: str) -> int:
    """Return a deterministic nearest-integer-VND MAE using half-up rounding."""
    if not folds:
        return 0
    total_error = sum(getattr(fold, field) for fold in folds)
    return (total_error + len(folds) // 2) // len(folds)


def _metrics(folds: tuple[LedgerForecastFold, ...]) -> LedgerBacktestMetrics:
    return LedgerBacktestMetrics(
        fold_count=len(folds),
        mae_income_vnd=_rounded_mae(folds, "absolute_error_income_vnd"),
        mae_expense_vnd=_rounded_mae(folds, "absolute_error_expense_vnd"),
        mae_cash_outflow_vnd=_rounded_mae(folds, "absolute_error_cash_outflow_vnd"),
        mae_net_vnd=_rounded_mae(folds, "absolute_error_net_vnd"),
    )


def _walk_forward_targets(
    month_starts: list[date],
) -> tuple[tuple[int, Literal["development", "holdout"]], ...]:
    """Provide one target/split sequence shared by serving and evaluation."""
    fold_count = len(month_starts) - _TRAINING_MONTHS
    first_holdout_index = len(month_starts) - min(_HOLDOUT_FOLDS, fold_count)
    return tuple(
        (
            target_index,
            "holdout" if target_index >= first_holdout_index else "development",
        )
        for target_index in range(_TRAINING_MONTHS, len(month_starts))
    )


def _load_ledger_history(connection: Connection, session_id: str) -> _LedgerHistory:
    dataset = connection.execute(
        select(
            demo_datasets.c.id,
            demo_datasets.c.snapshot_id,
            demo_datasets.c.basis,
            demo_datasets.c.seed_version,
            demo_datasets.c.as_of_date,
            demo_datasets.c.history_start,
            demo_datasets.c.history_end,
        ).where(demo_datasets.c.session_id == session_id)
    ).mappings().first()
    if dataset is None:
        raise LedgerDatasetNotFoundError("session has no synthetic ledger dataset")

    month_starts = _complete_months(
        dataset["history_start"], dataset["history_end"], dataset["as_of_date"]
    )
    if len(month_starts) < _TRAINING_MONTHS + 1:
        raise InsufficientLedgerHistoryError(
            f"forecast requires at least {_TRAINING_MONTHS + 1} complete ledger months"
        )

    month_ends = {
        month: date(month.year, month.month, calendar.monthrange(month.year, month.month)[1])
        for month in month_starts
    }
    rows = connection.execute(
        select(
            ledger_transactions.c.transaction_date,
            ledger_transactions.c.direction,
            ledger_transactions.c.amount_vnd,
            canonical_transaction_type_expression().label("transaction_type"),
            ledger_bill_splits.c.receivable_vnd.label("bill_receivable_vnd"),
        )
        .select_from(
            ledger_transactions.outerjoin(
                ledger_transaction_semantics,
                ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
            ).outerjoin(
                ledger_extended_transaction_semantics,
                ledger_extended_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
            ).outerjoin(
                ledger_bill_splits,
                and_(
                    ledger_bill_splits.c.session_id == ledger_transactions.c.session_id,
                    ledger_bill_splits.c.dataset_id == ledger_transactions.c.dataset_id,
                    ledger_bill_splits.c.source_row_key == ledger_transactions.c.row_key,
                ),
            )
        )
        .where(
            ledger_transactions.c.session_id == session_id,
            ledger_transactions.c.dataset_id == dataset["id"],
            ledger_transactions.c.transaction_date >= month_starts[0],
            ledger_transactions.c.transaction_date <= month_ends[month_starts[-1]],
            ledger_transactions.c.transaction_date < dataset["as_of_date"],
        )
        .order_by(ledger_transactions.c.transaction_date, ledger_transactions.c.id)
    ).all()
    overlay_rows = connection.execute(
        select(
            ledger_reconciliation_entries.c.transaction_date,
            ledger_reconciliation_entries.c.direction,
            ledger_reconciliation_entries.c.amount_vnd,
            ledger_reconciliation_entries.c.category,
        ).where(
            ledger_reconciliation_entries.c.session_id == session_id,
            ledger_reconciliation_entries.c.dataset_id == dataset["id"],
            ledger_reconciliation_entries.c.transaction_date >= month_starts[0],
            ledger_reconciliation_entries.c.transaction_date <= month_ends[month_starts[-1]],
            ledger_reconciliation_entries.c.transaction_date < dataset["as_of_date"],
        )
    ).all()
    rows.extend(
        reconciliation_metric_row(
            transaction_date=row.transaction_date,
            direction=row.direction,
            amount_vnd=row.amount_vnd,
            category=row.category,
        )
        for row in overlay_rows
    )

    mutable_totals = {month: [0, 0, 0, 0] for month in month_starts}
    for row in rows:
        transaction_month = _month_start(row.transaction_date)
        bucket = mutable_totals.get(transaction_month)
        if bucket is None:
            continue
        transaction_type = row.transaction_type
        bucket[3] += gross_cash_outflow_contribution(
            row.direction, transaction_type, row.amount_vnd
        )
        if transaction_type in RECOGNIZED_INCOME_TYPES:
            bucket[0] += recognized_income_contribution(transaction_type, row.amount_vnd)
        elif transaction_type in {"expense", "refund"}:
            bucket[1] += personal_expense_contribution(
                transaction_type,
                row.amount_vnd,
                bill_receivable_vnd=row.bill_receivable_vnd,
            )
            if transaction_type == "expense":
                # Personal expense excludes the payer's receivable share;
                # cash flow still includes the original full cash advance.
                bucket[2] -= int(row.bill_receivable_vnd or 0)
        elif transaction_type in {"debt_principal_repayment", "paid_on_behalf"}:
            bucket[2] -= row.amount_vnd
        elif transaction_type == "receivable":
            bucket[2] += row.amount_vnd
        elif transaction_type == "internal_transfer":
            # The expanded seed validates equal/opposite legs in one period;
            # an internal move is not external monthly income or expense.
            continue
        else:
            raise LedgerForecastError("ledger contains an unsupported canonical transaction type")
    totals = {
        month: _MonthlyTotals(
            income_vnd=values[0],
            expense_vnd=values[1],
            cash_adjustment_vnd=values[2],
            cash_outflow_vnd=values[3],
        )
        for month, values in mutable_totals.items()
    }
    return _LedgerHistory(
        dataset_id=dataset["id"],
        snapshot_id=dataset["snapshot_id"],
        basis=dataset["basis"],
        seed_version=dataset["seed_version"],
        history_start=dataset["history_start"],
        history_end=dataset["history_end"],
        as_of_date=dataset["as_of_date"],
        history_scope=(
            "seed_plus_confirmed_reconciliation" if overlay_rows else "seed_only"
        ),
        month_starts=month_starts,
        totals=totals,
    )


def _build_fold(
    month_starts: list[date],
    totals: dict[date, _MonthlyTotals],
    target_index: int,
    split: Literal["development", "holdout"],
) -> LedgerForecastFold:
    training_starts = month_starts[target_index - _TRAINING_MONTHS : target_index]
    training_totals = [totals[month] for month in training_starts]
    predicted_income = _median_three(tuple(item.income_vnd for item in training_totals))
    predicted_expense = _median_three(tuple(item.expense_vnd for item in training_totals))
    predicted_cash_outflow = _median_three(
        tuple(item.cash_outflow_vnd for item in training_totals)
    )
    predicted_net = _median_three(tuple(item.net_cashflow_vnd for item in training_totals))
    actual = totals[month_starts[target_index]]
    actual_net = actual.net_cashflow_vnd

    return LedgerForecastFold(
        forecast_month=month_starts[target_index].strftime("%Y-%m"),
        training_months=tuple(month.strftime("%Y-%m") for month in training_starts),
        split=split,
        predicted_income_vnd=predicted_income,
        actual_income_vnd=actual.income_vnd,
        absolute_error_income_vnd=abs(predicted_income - actual.income_vnd),
        predicted_expense_vnd=predicted_expense,
        actual_expense_vnd=actual.expense_vnd,
        absolute_error_expense_vnd=abs(predicted_expense - actual.expense_vnd),
        predicted_cash_outflow_vnd=predicted_cash_outflow,
        actual_cash_outflow_vnd=actual.cash_outflow_vnd,
        absolute_error_cash_outflow_vnd=abs(
            predicted_cash_outflow - actual.cash_outflow_vnd
        ),
        predicted_net_vnd=predicted_net,
        actual_net_vnd=actual_net,
        absolute_error_net_vnd=abs(predicted_net - actual_net),
    )


def _method_fold(
    predicted_income: int,
    predicted_expense: int,
    predicted_cash_outflow: int,
    actual: _MonthlyTotals,
    predicted_net: int | None = None,
) -> LedgerMethodFold:
    actual_net = actual.net_cashflow_vnd
    resolved_predicted_net = (
        predicted_income - predicted_expense if predicted_net is None else predicted_net
    )
    return LedgerMethodFold(
        predicted_income_vnd=predicted_income,
        predicted_expense_vnd=predicted_expense,
        predicted_cash_outflow_vnd=predicted_cash_outflow,
        predicted_net_vnd=resolved_predicted_net,
        actual_income_vnd=actual.income_vnd,
        actual_expense_vnd=actual.expense_vnd,
        actual_cash_outflow_vnd=actual.cash_outflow_vnd,
        actual_net_vnd=actual_net,
        absolute_error_income_vnd=abs(predicted_income - actual.income_vnd),
        absolute_error_expense_vnd=abs(predicted_expense - actual.expense_vnd),
        absolute_error_cash_outflow_vnd=abs(
            predicted_cash_outflow - actual.cash_outflow_vnd
        ),
        absolute_error_net_vnd=abs(resolved_predicted_net - actual_net),
    )


def _build_evaluation_fold(
    month_starts: list[date],
    totals: dict[date, _MonthlyTotals],
    target_index: int,
    split: Literal["development", "holdout"],
) -> LedgerBaselineEvaluationFold:
    target_month = month_starts[target_index]
    last_value_month = month_starts[target_index - 1]
    rolling_median_starts = month_starts[target_index - _TRAINING_MONTHS : target_index]
    rolling_median = _build_fold(month_starts, totals, target_index, split)
    last_value_totals = totals[last_value_month]
    actual = totals[target_month]
    return LedgerBaselineEvaluationFold(
        forecast_month=target_month.strftime("%Y-%m"),
        split=split,
        last_value_training_month=last_value_month.strftime("%Y-%m"),
        rolling_median_training_months=tuple(
            month.strftime("%Y-%m") for month in rolling_median_starts
        ),
        last_value=_method_fold(
            last_value_totals.income_vnd,
            last_value_totals.expense_vnd,
            last_value_totals.cash_outflow_vnd,
            actual,
            last_value_totals.net_cashflow_vnd,
        ),
        rolling_median=_method_fold(
            rolling_median.predicted_income_vnd,
            rolling_median.predicted_expense_vnd,
            rolling_median.predicted_cash_outflow_vnd,
            actual,
            rolling_median.predicted_net_vnd,
        ),
    )


def _metric_for_method(
    folds: tuple[LedgerBaselineEvaluationFold, ...],
    method: Literal["last_value", "rolling_median"],
) -> LedgerMethodMetrics:
    method_folds = tuple(getattr(fold, method) for fold in folds)

    def mae(field: str) -> int:
        if not method_folds:
            return 0
        total_error = _total_method_error(
            method_folds, f"absolute_error_{field}_vnd"
        )
        return (total_error + len(method_folds) // 2) // len(method_folds)

    def wape(error_field: str, actual_field: str) -> float | None:
        denominator = sum(abs(getattr(fold, actual_field)) for fold in method_folds)
        if denominator == 0:
            return None
        numerator = sum(getattr(fold, error_field) for fold in method_folds)
        return numerator / denominator

    return LedgerMethodMetrics(
        fold_count=len(method_folds),
        mae_income_vnd=mae("income"),
        mae_expense_vnd=mae("expense"),
        mae_cash_outflow_vnd=mae("cash_outflow"),
        mae_net_vnd=mae("net"),
        wape_income_ratio=wape("absolute_error_income_vnd", "actual_income_vnd"),
        wape_expense_ratio=wape("absolute_error_expense_vnd", "actual_expense_vnd"),
        wape_cash_outflow_ratio=wape(
            "absolute_error_cash_outflow_vnd", "actual_cash_outflow_vnd"
        ),
        wape_net_ratio=wape("absolute_error_net_vnd", "actual_net_vnd"),
    )


def _total_method_error(folds: tuple[LedgerMethodFold, ...], field: str) -> int:
    return sum(getattr(fold, field) for fold in folds)


def _skill_vs_last_value(rolling_error: int, last_value_error: int) -> float | None:
    if last_value_error == 0:
        return None
    return 1 - rolling_error / last_value_error


def _comparison_metrics(
    folds: tuple[LedgerBaselineEvaluationFold, ...],
) -> LedgerBaselineComparisonMetrics:
    last_value = _metric_for_method(folds, "last_value")
    rolling_median = _metric_for_method(folds, "rolling_median")
    last_value_folds = tuple(fold.last_value for fold in folds)
    rolling_median_folds = tuple(fold.rolling_median for fold in folds)
    return LedgerBaselineComparisonMetrics(
        fold_count=len(folds),
        last_value=last_value,
        rolling_median=rolling_median,
        rolling_median_skill_vs_last_value_income=_skill_vs_last_value(
            _total_method_error(rolling_median_folds, "absolute_error_income_vnd"),
            _total_method_error(last_value_folds, "absolute_error_income_vnd"),
        ),
        rolling_median_skill_vs_last_value_expense=_skill_vs_last_value(
            _total_method_error(rolling_median_folds, "absolute_error_expense_vnd"),
            _total_method_error(last_value_folds, "absolute_error_expense_vnd"),
        ),
        rolling_median_skill_vs_last_value_cash_outflow=_skill_vs_last_value(
            _total_method_error(rolling_median_folds, "absolute_error_cash_outflow_vnd"),
            _total_method_error(last_value_folds, "absolute_error_cash_outflow_vnd"),
        ),
        rolling_median_skill_vs_last_value_net=_skill_vs_last_value(
            _total_method_error(rolling_median_folds, "absolute_error_net_vnd"),
            _total_method_error(last_value_folds, "absolute_error_net_vnd"),
        ),
    )


def _evaluate_history(history: _LedgerHistory) -> LedgerBaselineEvaluation:
    month_starts = history.month_starts
    totals = history.totals
    folds = tuple(
        _build_evaluation_fold(
            month_starts,
            totals,
            target_index,
            split,
        )
        for target_index, split in _walk_forward_targets(month_starts)
    )
    holdout_folds = tuple(fold for fold in folds if fold.split == "holdout")
    return LedgerBaselineEvaluation(
        folds=folds,
        overall=_comparison_metrics(folds),
        holdout=_comparison_metrics(holdout_folds),
    )


def evaluate_ledger_baselines(
    engine_or_connection: Engine | Connection,
    session_id: str,
) -> LedgerBaselineEvaluation:
    """Compare Last Value with rolling median on offline chronological folds.

    This diagnostic is intentionally separate from ``forecast_ledger`` and its
    API response. It uses the same complete-month history, target months, and
    three-fold holdout split. Last Value predicts income and expense from the
    immediately preceding complete month. WAPE is returned as a fraction of
    total absolute actuals, or None when that denominator is zero. Skill is
    ``1 - rolling_median_error_sum / last_value_error_sum`` and is None when
    Last Value's summed absolute error is zero. Using error sums avoids
    rounding MAE before comparing methods. No model is trained, persisted, or
    selected for serving.
    """

    def _run(connection: Connection) -> LedgerBaselineEvaluation:
        return _evaluate_history(_load_ledger_history(connection, session_id))

    if isinstance(engine_or_connection, Connection):
        return _run(engine_or_connection)
    with engine_or_connection.connect() as connection:
        return _run(connection)


def forecast_ledger(
    engine_or_connection: Engine | Connection,
    session_id: str,
) -> LedgerForecastResult:
    """Read one session's synthetic ledger and return a median baseline.

    The current forecast uses the three most recent complete months. The
    walk-forward backtest predicts each later month from its own three prior
    completed months, preserving chronological order. The last up to three
    folds are explicitly reported as holdout. No writes or cache are used.

    Raises ``LedgerDatasetNotFoundError`` when there is no manifest for this
    session and ``InsufficientLedgerHistoryError`` when fewer than four
    complete months are in the manifest, allowing a route to map them to 404
    and 422 respectively.
    """

    def _run(connection: Connection) -> LedgerForecastResult:
        history = _load_ledger_history(connection, session_id)
        month_starts = history.month_starts
        totals = history.totals

        folds = tuple(
            _build_fold(month_starts, totals, target_index, split)
            for target_index, split in _walk_forward_targets(month_starts)
        )
        holdout_folds = tuple(fold for fold in folds if fold.split == "holdout")
        backtest_metrics = _metrics(folds)
        holdout_metrics = _metrics(holdout_folds)

        recent = [totals[month] for month in month_starts[-_TRAINING_MONTHS:]]
        predicted_income = _median_three(tuple(item.income_vnd for item in recent))
        predicted_expense = _median_three(tuple(item.expense_vnd for item in recent))
        predicted_cash_outflow = _median_three(
            tuple(item.cash_outflow_vnd for item in recent)
        )
        # Preserve the served `predicted_net_vnd` contract: it is the
        # difference of the two served personal income/expense baselines.
        predicted_net = predicted_income - predicted_expense
        horizon_start = _next_month(month_starts[-1])
        horizon_end = date(
            horizon_start.year,
            horizon_start.month,
            calendar.monthrange(horizon_start.year, horizon_start.month)[1],
        )
        last_training_month = month_starts[-1]
        cutoff = date(
            last_training_month.year,
            last_training_month.month,
            calendar.monthrange(last_training_month.year, last_training_month.month)[1],
        )
        coverage_end = min(history.history_end, history.as_of_date - timedelta(days=1))
        training_months = tuple(month.strftime("%Y-%m") for month in month_starts[-_TRAINING_MONTHS:])
        artifact = LedgerForecastArtifact(
            dataset_id=history.dataset_id,
            snapshot_id=history.snapshot_id,
            source=LEDGER_FORECAST_SOURCE,
            source_table=(
                LEDGER_FORECAST_RECONCILIATION_SOURCE_TABLE
                if history.history_scope == "seed_plus_confirmed_reconciliation"
                else LEDGER_FORECAST_SOURCE_TABLE
            ),
            history_scope=history.history_scope,
            basis=history.basis,
            seed_version=history.seed_version,
            model_version=LEDGER_FORECAST_MODEL_VERSION,
            cutoff=cutoff,
            horizon_start=horizon_start,
            horizon_end=horizon_end,
            coverage_start=history.history_start,
            coverage_end=coverage_end,
            complete_month_count=len(month_starts),
            training_months=training_months,
            backtest_fold_count=len(folds),
            holdout=holdout_metrics,
            personal_expense_metric="actual_expense",
            stress_outflow_metric="cash_outflow",
        )

        return LedgerForecastResult(
            forecast_month=horizon_start.strftime("%Y-%m"),
            predicted_income_vnd=predicted_income,
            predicted_expense_vnd=predicted_expense,
            predicted_cash_outflow_vnd=predicted_cash_outflow,
            predicted_net_vnd=predicted_net,
            basis=history.basis,
            seed_version=history.seed_version,
            backtest=LedgerBacktestResult(
                **backtest_metrics.__dict__,
                folds=folds,
                holdout=holdout_metrics,
            ),
            artifact=artifact,
        )

    if isinstance(engine_or_connection, Connection):
        return _run(engine_or_connection)
    with engine_or_connection.connect() as connection:
        return _run(connection)
