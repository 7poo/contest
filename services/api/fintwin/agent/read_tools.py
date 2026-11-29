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
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.engine import Connection

from ..db_schema import demo_datasets, financial_snapshots, sessions
from ..ledger_forecast import _complete_months, forecast_ledger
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
    metric: Literal["net_cashflow", "actual_expense", "savings_rate"]
    source: Literal["planned", "ledger"]
    period: str
    filters: dict[str, str] = Field(default_factory=dict)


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
class ProfileReadResult:
    snapshot_id: str
    as_of: date
    balance_vnd: int
    reserve_vnd: int


@dataclass(frozen=True)
class MetricReadResult:
    snapshot_id: str
    metric: str
    value: int | float
    unit: Literal["vnd", "ratio"]
    source: Literal["planned", "ledger"]
    period: str
    period_start: str
    period_end: str
    filters: tuple[tuple[str, str], ...]
    basis: Literal["synthetic"] | None
    seed_version: str | None


@dataclass(frozen=True)
class ForecastProvenance:
    source: Literal["ledger"]
    basis: Literal["synthetic"]
    seed_version: str
    ledger_snapshot_id: str
    method: Literal["median_last_3_complete_months"]
    training_months: tuple[str, str, str]
    # Inclusive month-end of the newest complete observed month used as the
    # forecast cutoff. Manifest history beyond this date is not used.
    history_cutoff_date: date


@dataclass(frozen=True)
class MonthlyForecastReadResult:
    snapshot_id: str
    forecast_month: str
    predicted_income_vnd: int
    predicted_expense_vnd: int
    predicted_net_vnd: int
    provenance: ForecastProvenance


ReadToolResult = ProfileReadResult | MetricReadResult | MonthlyForecastReadResult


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
    METRIC = "metric.query"
    MONTHLY_FORECAST = "forecast.monthly_ledger"

    def __init__(self, context: AuthenticatedReadContext):
        self._context = context

    @property
    def tool_names(self) -> tuple[str, ...]:
        return (self.PROFILE, self.METRIC, self.MONTHLY_FORECAST)

    def execute(self, name: str, arguments: Mapping[str, object] | None = None) -> ReadToolResult:
        if name not in self.tool_names:
            raise UnknownReadToolError(f"unknown read tool {name!r}")
        raw_arguments = {} if arguments is None else arguments
        if not isinstance(raw_arguments, Mapping):
            raise InvalidReadToolArguments("tool arguments must be an object")

        argument_type = {
            self.PROFILE: _NoArguments,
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
        elif name == self.METRIC:
            result = self._read_metric(parsed)
        else:
            result = self._read_monthly_forecast(parsed)
        _assert_current_snapshot(self._context)
        return result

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

        return ProfileReadResult(
            snapshot_id=context.snapshot_id,
            as_of=row.as_of_date,
            balance_vnd=row.balance_vnd,
            reserve_vnd=row.reserve_vnd,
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
            source=result.source,
            period=result.period,
            period_start=result.period_start,
            period_end=result.period_end,
            filters=tuple(sorted(result.filters.items())),
            basis=result.basis,
            seed_version=result.seed_version,
        )

    def _read_monthly_forecast(self, _arguments: _NoArguments) -> MonthlyForecastReadResult:
        context = self._context
        forecast = forecast_ledger(context.connection, context.session_id)
        dataset = context.connection.execute(
            select(
                demo_datasets.c.snapshot_id,
                demo_datasets.c.basis,
                demo_datasets.c.seed_version,
                demo_datasets.c.history_start,
                demo_datasets.c.history_end,
                demo_datasets.c.as_of_date,
            ).where(demo_datasets.c.session_id == context.session_id)
        ).first()
        if dataset is None:
            # `forecast_ledger()` normally raises first; retain an explicit
            # guard so this result cannot claim missing provenance.
            raise ReadContextError("authenticated session has no ledger provenance")
        if dataset.seed_version != forecast.seed_version or dataset.basis != forecast.basis:
            raise StaleReadSnapshot("ledger provenance changed while the forecast was computed")
        complete_months = _complete_months(
            dataset.history_start,
            dataset.history_end,
            dataset.as_of_date,
        )
        if len(complete_months) < 3:
            raise ReadContextError("ledger history has no complete forecast training window")
        training_months = tuple(month.strftime("%Y-%m") for month in complete_months[-3:])
        last_training_month = complete_months[-1]
        history_cutoff_date = date(
            last_training_month.year,
            last_training_month.month,
            calendar.monthrange(last_training_month.year, last_training_month.month)[1],
        )
        return MonthlyForecastReadResult(
            snapshot_id=context.snapshot_id,
            forecast_month=forecast.forecast_month,
            predicted_income_vnd=forecast.predicted_income_vnd,
            predicted_expense_vnd=forecast.predicted_expense_vnd,
            predicted_net_vnd=forecast.predicted_net_vnd,
            provenance=ForecastProvenance(
                source="ledger",
                basis=forecast.basis,
                seed_version=forecast.seed_version,
                ledger_snapshot_id=dataset.snapshot_id,
                method="median_last_3_complete_months",
                training_months=training_months,
                history_cutoff_date=history_cutoff_date,
            ),
        )
