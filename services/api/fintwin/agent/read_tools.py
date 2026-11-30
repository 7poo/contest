"""Provider-neutral, read-only tools for a future agent adapter.

The adapter receives a registry already bound to the authenticated server
session and its current snapshot. Tool arguments contain no owner or
snapshot identifiers, and every invocation rechecks that snapshot before
and after reading. Results are small typed aggregates; this module exposes
no raw ledger rows and no write/confirmation operations.
"""

from __future__ import annotations

import calendar
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.engine import Connection

from ..db_schema import demo_datasets, financial_snapshots, goals, sessions
from ..ledger_forecast import (
    LEDGER_FORECAST_MODEL_VERSION,
    LedgerBacktestMetrics,
    forecast_ledger,
)
from ..personalization import (
    PREFERENCE_SIGNAL_SOURCE,
    PREFERENCE_VERSION,
    PriorityPreference,
    compute_priority_preference,
    fetch_draft_history,
)
from ..semantic.registry import LedgerDatasetNotFound, query_metric


class ReadToolError(ValueError):
    """Base error for a rejected read-tool call."""


class UnknownReadToolError(ReadToolError):
    """The requested name is not in the read-only tool allowlist."""


class InvalidReadToolArguments(ReadToolError):
    """Arguments do not match the typed schema for the selected tool."""


class ReadContextError(ReadToolError):
    """The server context has no session-owned current snapshot."""


class StaleReadSnapshot(ReadToolError):
    """The snapshot pinned to the turn is no longer current."""


class LedgerPeriodNotCovered(ReadToolError):
    """Requested metric period is not fully represented by the ledger."""

    def __init__(self, requested_start: date, requested_end: date, covered_start: date, covered_end: date):
        super().__init__("requested period is outside the available ledger coverage")
        self.requested_start = requested_start
        self.requested_end = requested_end
        self.covered_start = covered_start
        self.covered_end = covered_end


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _MetricArguments(_Arguments):
    metric: Literal[
        "net_cashflow", "actual_expense", "savings_rate", "cash_outflow", "total_income"
    ]
    source: Literal["planned", "ledger"]
    period: str
    filters: dict[str, str] = Field(default_factory=dict)
    metric_version: Literal["v1", "v2"] = "v1"
    group_by: Literal["date", "category", "month"] | None = None


class _CompletenessArguments(_Arguments):
    task: Literal["goal_planning"]
    goal_id: str | None = None
    horizon_date: str | None = None


class _NoArguments(_Arguments):
    pass


@dataclass(frozen=True)
class AuthenticatedReadContext:
    """Server-owned session/snapshot context for one read-tool registry.

    Construct this only after bearer authentication. `authenticated_session_id`
    must come from the authenticated session row, and `expected_snapshot_id`
    must be the snapshot already validated for the active turn. Neither value
    is part of a tool's argument schema.
    """

    connection: Connection
    session_id: str
    snapshot_id: str


@dataclass(frozen=True)
class ProfileGoalReadResult:
    goal_id: str
    name: str
    target_vnd: int
    funded_vnd: int
    deadline: date
    priority: int
    hard_deadline: bool


@dataclass(frozen=True)
class ProfileReadResult:
    snapshot_id: str
    as_of: date
    balance_vnd: int
    reserve_vnd: int
    goals: tuple[ProfileGoalReadResult, ...]


def assess_task_completeness(
    profile: ProfileReadResult,
    *,
    task: Literal["goal_planning"],
    goal_id: str | None = None,
    horizon_date: date | None = None,
) -> ProfileCompletenessReadResult:
    """Check planning prerequisites using only the validated current profile.

    This read-only assessment never invents unknown fields such as external
    debt. A goal ID must belong to this snapshot. The result is suitable as a
    workflow readiness gate; it does not write or change the workflow.
    """
    if task != "goal_planning":  # pragma: no cover - Pydantic Literal guard.
        raise InvalidReadToolArguments("unsupported completeness task")
    goals_by_id = {goal.goal_id: goal for goal in profile.goals}
    if goal_id is not None and goal_id not in goals_by_id:
        raise InvalidReadToolArguments("goal_id is not in the current profile snapshot")

    if profile.as_of.month == 12:
        next_month_start = (
            None
            if profile.as_of.year == 9999
            else date(profile.as_of.year + 1, 1, 1)
        )
    else:
        next_month_start = date(profile.as_of.year, profile.as_of.month + 1, 1)
    if next_month_start is None:
        required_horizon = profile.as_of
    else:
        stress_month_end = date(
            next_month_start.year,
            next_month_start.month,
            calendar.monthrange(next_month_start.year, next_month_start.month)[1],
        )
        required_dates = [stress_month_end, *(goal.deadline for goal in profile.goals)]
        required_horizon = max(required_dates)

    missing_fields = []
    if goal_id is None:
        missing_fields.append("goal")
    if horizon_date is None:
        missing_fields.append("horizon_date")

    blocking_issues = []
    if not profile.goals:
        blocking_issues.append("no_available_goals")
    if any(goal.deadline < profile.as_of for goal in profile.goals):
        blocking_issues.append("overdue_goal")
    if next_month_start is None:
        blocking_issues.append("no_representable_future_month")
    if horizon_date is not None:
        try:
            maximum_horizon = profile.as_of + timedelta(days=365 * 10)
        except OverflowError:
            maximum_horizon = date.max
        if horizon_date < profile.as_of:
            blocking_issues.append("horizon_before_snapshot")
        elif horizon_date > maximum_horizon:
            blocking_issues.append("horizon_exceeds_maximum")
        elif horizon_date < required_horizon:
            blocking_issues.append("horizon_does_not_cover_goal_deadlines_and_stress_month")

    return ProfileCompletenessReadResult(
        snapshot_id=profile.snapshot_id,
        task=task,
        complete=not missing_fields and not blocking_issues,
        missing_fields=tuple(missing_fields),
        blocking_issues=tuple(blocking_issues),
        required_horizon_date=required_horizon,
    )


@dataclass(frozen=True)
class ProfileCompletenessReadResult:
    snapshot_id: str
    task: Literal["goal_planning"]
    complete: bool
    missing_fields: tuple[str, ...]
    blocking_issues: tuple[str, ...]
    required_horizon_date: date


@dataclass(frozen=True)
class DeclaredGoalPreference:
    goal_id: str
    priority: int
    hard_deadline: bool


@dataclass(frozen=True)
class DeclaredProfilePreferences:
    source: Literal["current_snapshot"]
    reserve_floor_vnd: int
    goals: tuple[DeclaredGoalPreference, ...]


@dataclass(frozen=True)
class ProfilePreferencesReadResult:
    snapshot_id: str
    declared: DeclaredProfilePreferences
    confirmed_choices: PriorityPreference


@dataclass(frozen=True)
class MetricReadResult:
    snapshot_id: str
    metric: str
    value: int | float | None
    unit: Literal["vnd", "ratio"]
    metric_version: Literal["v1", "v2"]
    source: Literal["planned", "ledger"]
    period: str
    period_start: str
    period_end: str
    filters: tuple[tuple[str, str], ...]
    basis: Literal["synthetic"] | None
    seed_version: str | None
    history_scope: Literal["seed_only", "seed_plus_confirmed_reconciliation"] | None = None
    group_by: Literal["date", "category", "month"] | None = None
    groups: tuple[MetricGroupReadResult, ...] | None = None


@dataclass(frozen=True)
class MetricGroupReadResult:
    key: str
    value: int


@dataclass(frozen=True)
class ForecastProvenance:
    source: Literal["ledger"]
    source_table: Literal[
        "ledger_transactions",
        "ledger_transactions+ledger_reconciliation_entries",
    ]
    history_scope: Literal["seed_only", "seed_plus_confirmed_reconciliation"]
    basis: Literal["synthetic"]
    seed_version: str
    ledger_snapshot_id: str
    model_version: str
    method: Literal["median_last_3_complete_months"]
    training_months: tuple[str, str, str]
    cutoff: date
    horizon_start: date
    horizon_end: date
    coverage_start: date
    coverage_end: date
    complete_month_count: int
    backtest_fold_count: int
    holdout: LedgerBacktestMetrics
    # Kept as an alias for existing internal callers; the public provenance
    # field is `cutoff`.
    history_cutoff_date: date
    personal_expense_metric: Literal["actual_expense"]
    stress_outflow_metric: Literal["cash_outflow"]


@dataclass(frozen=True)
class MonthlyForecastReadResult:
    snapshot_id: str
    forecast_month: str
    predicted_income_vnd: int
    predicted_expense_vnd: int
    predicted_cash_outflow_vnd: int
    predicted_net_vnd: int
    provenance: ForecastProvenance


ReadToolResult = (
    ProfileReadResult
    | ProfileCompletenessReadResult
    | ProfilePreferencesReadResult
    | MetricReadResult
    | MonthlyForecastReadResult
)


def bind_authenticated_read_context(
    connection: Connection,
    *,
    authenticated_session_id: str,
    expected_snapshot_id: str,
) -> AuthenticatedReadContext:
    """Bind internal tools to an authenticated owner and a pinned snapshot.

    Call after the route authenticates the bearer token and validates the
    request's snapshot against the active session. This repeats the check at
    the data boundary so internal callers cannot accidentally bind stale
    context.
    """
    context = AuthenticatedReadContext(
        connection=connection,
        session_id=authenticated_session_id,
        snapshot_id=expected_snapshot_id,
    )
    _assert_current_snapshot(context)
    return context


def _assert_current_snapshot(context: AuthenticatedReadContext) -> None:
    session_row = context.connection.execute(
        select(sessions.c.current_snapshot_id).where(sessions.c.id == context.session_id)
    ).first()
    if session_row is None or session_row.current_snapshot_id is None:
        raise ReadContextError("authenticated session has no current snapshot")
    if session_row.current_snapshot_id != context.snapshot_id:
        raise StaleReadSnapshot("snapshot changed; retry with the current profile")

    snapshot_row = context.connection.execute(
        select(financial_snapshots.c.id).where(
            financial_snapshots.c.id == context.snapshot_id,
            financial_snapshots.c.session_id == context.session_id,
        )
    ).first()
    if snapshot_row is None:
        raise ReadContextError("snapshot is not owned by the authenticated session")


class ReadToolRegistry:
    """Typed allowlist bound to one authenticated session and snapshot."""

    PROFILE = "profile.read"
    COMPLETENESS = "profile.completeness"
    PREFERENCES = "profile.preferences"
    METRIC = "metric.query"
    MONTHLY_FORECAST = "forecast.monthly_ledger"

    def __init__(self, context: AuthenticatedReadContext):
        self._context = context

    @property
    def tool_names(self) -> tuple[str, ...]:
        return (
            self.PROFILE,
            self.COMPLETENESS,
            self.PREFERENCES,
            self.METRIC,
            self.MONTHLY_FORECAST,
        )

    def execute(self, name: str, arguments: Mapping[str, object] | None = None) -> ReadToolResult:
        if name not in self.tool_names:
            raise UnknownReadToolError(f"unknown read tool {name!r}")
        raw_arguments = {} if arguments is None else arguments
        if not isinstance(raw_arguments, Mapping):
            raise InvalidReadToolArguments("tool arguments must be an object")

        argument_type = {
            self.PROFILE: _NoArguments,
            self.COMPLETENESS: _CompletenessArguments,
            self.PREFERENCES: _NoArguments,
            self.METRIC: _MetricArguments,
            self.MONTHLY_FORECAST: _NoArguments,
        }[name]
        try:
            parsed = argument_type.model_validate(raw_arguments)
        except ValidationError as exc:
            raise InvalidReadToolArguments(f"invalid arguments for {name!r}") from exc

        _assert_current_snapshot(self._context)
        if name == self.PROFILE:
            result = self._read_profile(parsed)
        elif name == self.COMPLETENESS:
            result = self._read_completeness(parsed)
        elif name == self.PREFERENCES:
            result = self._read_preferences(parsed)
        elif name == self.METRIC:
            result = self._read_metric(parsed)
        else:
            result = self._read_monthly_forecast(parsed)
        _assert_current_snapshot(self._context)
        return result

    def _read_completeness(
        self, arguments: _CompletenessArguments
    ) -> ProfileCompletenessReadResult:
        horizon_date = None
        if arguments.horizon_date is not None:
            try:
                horizon_date = date.fromisoformat(arguments.horizon_date)
            except ValueError as exc:
                raise InvalidReadToolArguments("horizon_date must be YYYY-MM-DD") from exc
            if horizon_date.isoformat() != arguments.horizon_date:
                raise InvalidReadToolArguments("horizon_date must be canonical YYYY-MM-DD")
        return assess_task_completeness(
            self._read_profile(_NoArguments()),
            task=arguments.task,
            goal_id=arguments.goal_id,
            horizon_date=horizon_date,
        )

    def _read_preferences(self, _arguments: _NoArguments) -> ProfilePreferencesReadResult:
        context = self._context
        profile = self._read_profile(_NoArguments())
        history_preference = compute_priority_preference(
            fetch_draft_history(context.connection, session_id=context.session_id)
        )
        valid_goal_ids = {goal.goal_id for goal in profile.goals}
        preference = PriorityPreference(
            version=history_preference.version,
            signal_source=PREFERENCE_SIGNAL_SOURCE,
            confirmed_signal_count=history_preference.confirmed_signal_count,
            priority_hint={
                goal_id: hint
                for goal_id, hint in history_preference.priority_hint.items()
                if goal_id in valid_goal_ids
            },
            explanation=history_preference.explanation,
            explanations={
                goal_id: explanation
                for goal_id, explanation in history_preference.explanations.items()
                if goal_id in valid_goal_ids
            },
        )
        if preference.version != PREFERENCE_VERSION:
            raise ReadContextError("preference version is unsupported")
        return ProfilePreferencesReadResult(
            snapshot_id=profile.snapshot_id,
            declared=DeclaredProfilePreferences(
                source="current_snapshot",
                reserve_floor_vnd=profile.reserve_vnd,
                goals=tuple(
                    DeclaredGoalPreference(
                        goal_id=goal.goal_id,
                        priority=goal.priority,
                        hard_deadline=goal.hard_deadline,
                    )
                    for goal in profile.goals
                ),
            ),
            confirmed_choices=preference,
        )

    def _read_profile(self, _arguments: _NoArguments) -> ProfileReadResult:
        context = self._context
        row = context.connection.execute(
            select(
                financial_snapshots.c.as_of_date,
                financial_snapshots.c.balance_vnd,
                financial_snapshots.c.reserve_vnd,
            ).where(
                financial_snapshots.c.id == context.snapshot_id,
                financial_snapshots.c.session_id == context.session_id,
            )
        ).first()
        if row is None:
            raise StaleReadSnapshot("snapshot is no longer available")

        goal_rows = context.connection.execute(
            select(
                goals.c.id,
                goals.c.name,
                goals.c.target_vnd,
                goals.c.funded_vnd,
                goals.c.deadline,
                goals.c.priority,
                goals.c.hard_deadline,
            )
            .where(goals.c.snapshot_id == context.snapshot_id)
            .order_by(goals.c.priority, goals.c.name, goals.c.id)
        ).all()

        return ProfileReadResult(
            snapshot_id=context.snapshot_id,
            as_of=row.as_of_date,
            balance_vnd=row.balance_vnd,
            reserve_vnd=row.reserve_vnd,
            goals=tuple(
                ProfileGoalReadResult(
                    goal_id=goal.id,
                    name=goal.name,
                    target_vnd=goal.target_vnd,
                    funded_vnd=goal.funded_vnd,
                    deadline=goal.deadline,
                    priority=goal.priority,
                    hard_deadline=goal.hard_deadline,
                )
                for goal in goal_rows
            ),
        )

    def _read_metric(self, arguments: _MetricArguments) -> MetricReadResult:
        context = self._context
        coverage = None
        if arguments.source == "ledger":
            coverage = context.connection.execute(
                select(demo_datasets.c.history_start, demo_datasets.c.history_end).where(
                    demo_datasets.c.session_id == context.session_id
                )
            ).first()
            if coverage is None:
                raise LedgerDatasetNotFound("ledger history is not available for this session")
        result = query_metric(
            context.connection,
            context.session_id,
            arguments.metric,
            dict(arguments.filters),
            arguments.period,
            source=arguments.source,
            metric_version=arguments.metric_version,
            group_by=arguments.group_by,
        )
        if result.snapshot_id != context.snapshot_id:
            raise StaleReadSnapshot("metric result was calculated from a stale snapshot")
        if coverage is not None:
            period_start = date.fromisoformat(result.period_start)
            period_end = date.fromisoformat(result.period_end)
            if period_start < coverage.history_start or period_end > coverage.history_end:
                raise LedgerPeriodNotCovered(
                    period_start,
                    period_end,
                    coverage.history_start,
                    coverage.history_end,
                )
        return MetricReadResult(
            snapshot_id=result.snapshot_id,
            metric=result.metric,
            value=result.value,
            unit=result.unit,
            metric_version=result.metric_version,
            source=result.source,
            period=result.period,
            period_start=result.period_start,
            period_end=result.period_end,
            filters=tuple(sorted(result.filters.items())),
            basis=result.basis,
            seed_version=result.seed_version,
            history_scope=result.history_scope,
            group_by=result.group_by,
            groups=(
                tuple(MetricGroupReadResult(group.key, group.value) for group in result.groups)
                if result.groups is not None
                else None
            ),
        )

    def _read_monthly_forecast(self, _arguments: _NoArguments) -> MonthlyForecastReadResult:
        context = self._context
        forecast = forecast_ledger(context.connection, context.session_id)
        dataset = context.connection.execute(
            select(
                demo_datasets.c.id,
                demo_datasets.c.snapshot_id,
                demo_datasets.c.basis,
                demo_datasets.c.seed_version,
            ).where(demo_datasets.c.session_id == context.session_id)
        ).first()
        if dataset is None:
            # `forecast_ledger()` normally raises first; retain an explicit
            # guard so this result cannot claim missing provenance.
            raise ReadContextError("authenticated session has no ledger provenance")
        artifact = forecast.artifact
        if (
            dataset.id != artifact.dataset_id
            or dataset.snapshot_id != artifact.snapshot_id
            or dataset.seed_version != artifact.seed_version
            or dataset.basis != artifact.basis
            or artifact.source != "ledger"
            or artifact.model_version != LEDGER_FORECAST_MODEL_VERSION
        ):
            raise StaleReadSnapshot("ledger provenance changed while the forecast was computed")
        return MonthlyForecastReadResult(
            snapshot_id=context.snapshot_id,
            forecast_month=forecast.forecast_month,
            predicted_income_vnd=forecast.predicted_income_vnd,
            predicted_expense_vnd=forecast.predicted_expense_vnd,
            predicted_cash_outflow_vnd=forecast.predicted_cash_outflow_vnd,
            predicted_net_vnd=forecast.predicted_net_vnd,
            provenance=ForecastProvenance(
                source="ledger",
                source_table=artifact.source_table,
                history_scope=artifact.history_scope,
                basis=forecast.basis,
                seed_version=forecast.seed_version,
                ledger_snapshot_id=artifact.snapshot_id,
                model_version=artifact.model_version,
                method="median_last_3_complete_months",
                training_months=artifact.training_months,
                cutoff=artifact.cutoff,
                horizon_start=artifact.horizon_start,
                horizon_end=artifact.horizon_end,
                coverage_start=artifact.coverage_start,
                coverage_end=artifact.coverage_end,
                complete_month_count=artifact.complete_month_count,
                backtest_fold_count=artifact.backtest_fold_count,
                holdout=artifact.holdout,
                history_cutoff_date=artifact.cutoff,
                personal_expense_metric=artifact.personal_expense_metric,
                stress_outflow_metric=artifact.stress_outflow_metric,
            ),
        )
