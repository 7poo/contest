"""L3 Financial Semantic Layer: a typed, internal metric registry (IL01).

This is **not** a new query gate exposed to a model -- per
`docs/architecture-intelligence-layers.md` section 4, the Financial
Semantic Layer is an internal registry that a typed server tool calls,
never something an LLM talks to with free-form filters/SQL. `query_metric`
below is that registry's one public entry point: it validates
`metric`/`filters`/`period` against a small YAML-defined set *before*
touching SQL, then builds its one and only database query with SQLAlchemy
Core `select()` and bound parameters -- never Python string formatting of
a filter value into SQL text (no f-string/`%`/`.format()` touches a SQL
string anywhere below).

Metric definitions (`metrics.yaml`, next to this file) are loaded once at
import time, not re-read per call -- see `_METRICS`/`_KNOWN_CATEGORIES`
below.

Design choices worth stating explicitly (judgment calls, not given facts
-- same discipline `optimizer.py`'s own module docstring uses):

- **"category" has no real column yet.** `cashflow_items` (`db_schema.py`)
  has no normalized category column -- only free-text `label` and a
  boolean `essential`. `actual_expense`'s `category` filter is therefore
  an exact match against `label`, restricted to `metrics.yaml`'s
  `known_categories` enum. A real column is a `db_schema.py` change
  (Backend/data's file), out of this slice's scope.
- **Recurrence is expanded in Python, not SQL.** A `recurrence='monthly'`
  row's stored `due_date` is only its *first* occurrence (see
  `finance._occurrences()`'s own docstring). Pushing the requested period's
  date window into the SQL `WHERE` clause would silently miss later
  monthly occurrences landing inside the period despite a `due_date`
  outside it -- the exact bug class B05.1 already fixed for
  `finance.cashflow()`. So the SQL here filters only on `snapshot_id`
  (a bound parameter) and fetches every matching row for that snapshot;
  the period's date window is then applied in Python by reusing
  `finance._occurrences()` (not a parallel reimplementation of the
  recurrence rule) to expand each row into its concrete occurrence dates
  before summing. The fixture is small (a handful of rows per snapshot),
  so this is a correctness choice, not a performance shortcut.
- **Float arithmetic is confined to `savings_rate`.** It is a ratio, never
  a money amount -- `AGENTS.md`'s "no float arithmetic on money" is about
  VND, not ratios; `net_cashflow`/`actual_expense` stay pure-integer VND
  throughout (see `_sum_amount`). `savings_rate` is clamped to `[0, 1]` per
  its own spec ("as a ratio 0..1") and reported as `0.0` when income is 0
  for the period (no income to save any fraction of) rather than raising
  -- a product judgment call, not a mathematical necessity, worth a second
  opinion if a future session disagrees.
- **`session_id` is trusted as already authenticated by the caller** --
  the same convention `repository.py`'s functions already use (they take
  `session_id` from `app.py`'s `current_session()` and never re-derive it).
  This module does not authenticate anything itself; there is no HTTP
  route here yet (IL01's own "file dự kiến" list does not include
  `app.py`). A future route wiring this up must derive `session_id` only
  from the authenticated session, never the request body, per `AGENTS.md`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Engine, select
from sqlalchemy.engine import Connection

from ..db_schema import cashflow_items, financial_snapshots, sessions
from ..finance import CashItem, _occurrences

_METRICS_YAML_PATH = Path(__file__).resolve().parent / "metrics.yaml"


class SemanticLayerError(ValueError):
    """Base class for any `query_metric()` validation/lookup failure.

    Subclasses `ValueError` so a future HTTP route can map it to 422 the
    same way `app.py` already maps a plain `ValueError` from `finance.py`/
    `optimizer.py` -- no new error-mapping convention needed there.
    """


class UnknownMetricError(SemanticLayerError):
    """`metric` is not one of the names defined in `metrics.yaml`."""


class UnknownFilterError(SemanticLayerError):
    """A filter key is not declared for this metric, or a filter value
    (e.g. `category`) is not in its known enum."""


class InvalidPeriodError(SemanticLayerError):
    """`period`/`compare` is not `"current_month"`, `"previous_month"`, or
    an explicit `"YYYY-MM-DD:YYYY-MM-DD"` range with start <= end."""


class UnknownSessionError(SemanticLayerError):
    """`session_id` has no row, or no current snapshot, in this store."""


@dataclass(frozen=True)
class MetricDefinition:
    """`source_table`/`source_columns` are documentation metadata only --
    an independent review flagged that `query_metric()`'s one `select()`
    always fetches all `cashflow_items` columns it needs regardless of a
    given metric's `source_columns` list (over-fetching is harmless here,
    the table has a handful of rows per snapshot), so narrowing
    `source_columns` in `metrics.yaml` does not narrow the actual query --
    it is not read anywhere in this module except by a human/future editor.
    """

    name: str
    description: str
    unit: Literal["vnd", "ratio"]
    source_table: str
    source_columns: tuple[str, ...]
    filters: tuple[str, ...]


def _load_metrics(path: Path = _METRICS_YAML_PATH) -> tuple[dict[str, MetricDefinition], frozenset]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    categories = frozenset(raw.get("known_categories", []))
    definitions: dict[str, MetricDefinition] = {}
    for name, spec in raw["metrics"].items():
        unit = spec["unit"]
        if unit not in ("vnd", "ratio"):
            raise ValueError(f"metric {name!r} in metrics.yaml has unknown unit {unit!r}")
        definitions[name] = MetricDefinition(
            name=name,
            description=spec["description"],
            unit=unit,
            source_table=spec["source_table"],
            source_columns=tuple(spec["source_columns"]),
            filters=tuple(spec.get("filters", [])),
        )
    return definitions, categories


# Loaded once at import time (module docstring) -- Python's own import
# caching means re-importing this module elsewhere in the process reuses
# this same module object instead of re-reading the file, so this is not
# re-parsed per request.
_METRICS, _KNOWN_CATEGORIES = _load_metrics()

_EXPLICIT_RANGE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}):(\d{4}-\d{2}-\d{2})$")


class _MetricRequestShape(BaseModel):
    """Pydantic shape/type gate -- runs before any domain-specific check or
    SQL. Deliberately permissive on *values* (`_validate_request()` below
    owns that, with clearer per-metric error messages); this only rejects
    structurally wrong input (wrong types entirely), e.g. `filters` not
    being a string-to-string mapping at all.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    metric: str
    filters: dict[str, str] = Field(default_factory=dict)
    period: str
    compare: str | None = None


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    first = date(year, month, 1)
    next_first = date(year + (month == 12), month % 12 + 1, 1)
    return first, next_first - timedelta(days=1)


def _check_period_syntax(value: str, label: str) -> None:
    """Syntax-only check (no `as_of` yet -- resolving `current_month`/
    `previous_month` into real dates needs the session's snapshot, fetched
    only after every validation in this function has already passed)."""
    if value in ("current_month", "previous_month"):
        return
    if _EXPLICIT_RANGE_RE.match(value):
        return
    raise InvalidPeriodError(
        f"{label} {value!r} must be 'current_month', 'previous_month', or an "
        "explicit 'YYYY-MM-DD:YYYY-MM-DD' range"
    )


def _resolve_period(period: str, as_of: date) -> tuple[date, date]:
    if period == "current_month":
        return _month_bounds(as_of.year, as_of.month)
    if period == "previous_month":
        last_day_of_prev_month = date(as_of.year, as_of.month, 1) - timedelta(days=1)
        return _month_bounds(last_day_of_prev_month.year, last_day_of_prev_month.month)
    match = _EXPLICIT_RANGE_RE.match(period)
    if match is None:  # pragma: no cover -- _check_period_syntax already rejected this earlier
        raise InvalidPeriodError(f"period {period!r} has invalid syntax")
    start, end = date.fromisoformat(match.group(1)), date.fromisoformat(match.group(2))
    if end < start:
        raise InvalidPeriodError(f"period end {end.isoformat()} precedes start {start.isoformat()}")
    return start, end


def _validate_request(
    metric: str, filters: dict[str, str], period: str, compare: str | None
) -> MetricDefinition:
    """Domain-specific checks beyond plain shape/type: metric membership,
    per-metric filter allowlist, category enum, period/compare syntax.
    Called only after `_MetricRequestShape` has already accepted the raw
    shape, and always before any SQL runs."""
    definition = _METRICS.get(metric)
    if definition is None:
        raise UnknownMetricError(f"unknown metric {metric!r}; known: {sorted(_METRICS)}")

    allowed_filter_keys = set(definition.filters)
    unknown_keys = set(filters) - allowed_filter_keys
    if unknown_keys:
        raise UnknownFilterError(
            f"metric {metric!r} does not accept filter(s) {sorted(unknown_keys)}; "
            f"allowed: {sorted(allowed_filter_keys)}"
        )
    if "category" in filters and filters["category"] not in _KNOWN_CATEGORIES:
        raise UnknownFilterError(
            f"unknown category {filters['category']!r}; known: {sorted(_KNOWN_CATEGORIES)}"
        )

    _check_period_syntax(period, "period")
    if compare is not None:
        _check_period_syntax(compare, "compare")
    return definition


def _sum_amount(
    rows: list,
    *,
    kind: Literal["income", "expense"],
    period_start: date,
    period_end: date,
    category: str | None,
) -> int:
    """Pure-integer VND sum, honoring `recurrence='monthly'` by reusing
    `finance._occurrences()` -- see module docstring for why this cannot be
    a plain `due_date BETWEEN` SQL filter. `int(row.amount_vnd)` is a
    defensive cast (DB driver already returns `int` for a BigInteger
    column); this never does float arithmetic."""
    total = 0
    for row in rows:
        if row.kind != kind:
            continue
        if category is not None and row.label != category:
            continue
        probe = CashItem(row.due_date, 0, row.label, row.recurrence)
        occurrences = _occurrences(probe, period_start, period_end)
        total += len(occurrences) * int(row.amount_vnd)
    return total


@dataclass(frozen=True)
class MetricResult:
    session_id: str
    snapshot_id: str
    metric: str
    value: int | float
    unit: Literal["vnd", "ratio"]
    period: str
    period_start: str
    period_end: str
    filters: dict[str, str]
    compare_period: str | None = None
    compare_value: int | float | None = None
    delta: int | float | None = None


def _compute(
    definition: MetricDefinition,
    rows: list,
    *,
    category: str | None,
    period_start: date,
    period_end: date,
) -> int | float:
    if definition.name == "net_cashflow":
        income = _sum_amount(
            rows, kind="income", period_start=period_start, period_end=period_end, category=None
        )
        expense = _sum_amount(
            rows, kind="expense", period_start=period_start, period_end=period_end, category=None
        )
        return income - expense
    if definition.name == "actual_expense":
        return _sum_amount(
            rows, kind="expense", period_start=period_start, period_end=period_end, category=category
        )
    if definition.name == "savings_rate":
        income = _sum_amount(
            rows, kind="income", period_start=period_start, period_end=period_end, category=None
        )
        expense = _sum_amount(
            rows, kind="expense", period_start=period_start, period_end=period_end, category=None
        )
        if income == 0:
            return 0.0
        return max(0.0, min(1.0, 1 - (expense / income)))
    raise UnknownMetricError(f"unknown metric {definition.name!r}")  # unreachable: _METRICS-sourced


def _current_snapshot(connection: Connection, session_id: str) -> tuple[str, date]:
    session_row = connection.execute(
        select(sessions.c.current_snapshot_id).where(sessions.c.id == session_id)
    ).first()
    if session_row is None or session_row.current_snapshot_id is None:
        raise UnknownSessionError(f"no current snapshot for session {session_id!r}")
    snapshot_id = session_row.current_snapshot_id
    snapshot_row = connection.execute(
        select(financial_snapshots.c.as_of_date).where(
            financial_snapshots.c.id == snapshot_id,
            financial_snapshots.c.session_id == session_id,
        )
    ).first()
    if snapshot_row is None:
        raise UnknownSessionError(f"snapshot {snapshot_id!r} not found for session {session_id!r}")
    return snapshot_id, snapshot_row.as_of_date


def query_metric(
    engine_or_connection: Engine | Connection,
    session_id: str,
    metric: str,
    filters: dict[str, str],
    period: str,
    compare: str | None = None,
) -> MetricResult:
    """The L3 registry's one public entry point (IL01.2).

    Validates shape (Pydantic, `_MetricRequestShape`) then domain rules
    (`_validate_request`) *before* any SQL runs, resolves the caller's
    current snapshot, fetches that snapshot's `cashflow_items` with one
    parameterized `select().where(cashflow_items.c.snapshot_id ==
    snapshot_id)` (bound parameter, never string-built), and computes the
    requested metric in pure Python/integer arithmetic (`_compute`/
    `_sum_amount`).

    Accepts either an `Engine` (opens and closes its own connection) or an
    already-open `Connection` (reused as-is, never closed here) -- the same
    flexibility `repository.py`'s functions give their callers. This is
    read-only and never needs to share a caller's write transaction, and
    never writes to `financial_snapshots`/`cashflow_items`/any other table.

    Raises a `SemanticLayerError` subclass (itself a `ValueError`) for any
    malformed/unknown `metric`/`filters`/`period`/`compare`, or an unknown
    `session_id` -- never silently ignores bad input.
    """
    try:
        shape = _MetricRequestShape(metric=metric, filters=filters, period=period, compare=compare)
    except ValidationError as exc:
        raise SemanticLayerError(f"malformed query_metric request: {exc}") from exc

    definition = _validate_request(shape.metric, shape.filters, shape.period, shape.compare)

    def _run(connection: Connection) -> MetricResult:
        snapshot_id, as_of = _current_snapshot(connection, session_id)
        period_start, period_end = _resolve_period(shape.period, as_of)
        rows = connection.execute(
            select(
                cashflow_items.c.kind,
                cashflow_items.c.amount_vnd,
                cashflow_items.c.due_date,
                cashflow_items.c.recurrence,
                cashflow_items.c.label,
            ).where(cashflow_items.c.snapshot_id == snapshot_id)
        ).all()
        category = shape.filters.get("category")
        value = _compute(
            definition, rows, category=category, period_start=period_start, period_end=period_end
        )

        compare_period = compare_value = delta = None
        if shape.compare is not None:
            cmp_start, cmp_end = _resolve_period(shape.compare, as_of)
            compare_value = _compute(
                definition, rows, category=category, period_start=cmp_start, period_end=cmp_end
            )
            compare_period = shape.compare
            delta = value - compare_value

        return MetricResult(
            session_id=session_id,
            snapshot_id=snapshot_id,
            metric=definition.name,
            value=value,
            unit=definition.unit,
            period=shape.period,
            period_start=period_start.isoformat(),
            period_end=period_end.isoformat(),
            filters=dict(shape.filters),
            compare_period=compare_period,
            compare_value=compare_value,
            delta=delta,
        )

    if isinstance(engine_or_connection, Connection):
        return _run(engine_or_connection)
    with engine_or_connection.connect() as connection:
        return _run(connection)
