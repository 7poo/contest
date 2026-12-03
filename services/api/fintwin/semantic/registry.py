"""L3 Financial Semantic Layer: a typed, internal metric registry (IL01).

This is **not** a new query gate exposed to a model -- per
`docs/architecture-intelligence-layers.md` section 4, the Financial
Semantic Layer is an internal registry that a typed server tool calls,
never something an LLM talks to with free-form filters/SQL. `query_metric`
below is that registry's one public entry point: it validates
`metric`/`filters`/`period`/`source` against a small YAML-defined set
*before* touching SQL, then builds database queries with SQLAlchemy Core
`select()` and bound parameters -- never Python string formatting of a
filter value into SQL text (no f-string/`%`/`.format()` touches a SQL
string anywhere below). The default `planned` source reads the current
snapshot's declared cashflow items; `ledger` reads this session's
synthetic dataset and normalized ledger categories.

Metric definitions (`metrics.yaml`, next to this file) are loaded once at
import time, not re-read per call -- see `_METRICS` and the source-specific
category allowlists
below.

Design choices worth stating explicitly (judgment calls, not given facts
-- same discipline `optimizer.py`'s own module docstring uses):

- **Planned and ledger categories differ by design.** `cashflow_items`
  (`db_schema.py`) has no normalized category column -- only free-text
  `label` and a boolean `essential`. For `source="planned"`,
  `actual_expense`'s `category` filter remains an exact match against that
  label and its existing `known_categories` enum. For `source="ledger"`,
  the filter matches `ledger_transactions.category`, validated against
  the normalized ledger enum in `metrics.yaml`.
- **Recurrence is expanded in Python, not SQL.** A `recurrence='monthly'`
  row's stored `due_date` is only its *first* occurrence (see
  `finance._occurrences()`'s own docstring). Pushing the requested period's
  date window into the SQL `WHERE` clause would silently miss later
  monthly occurrences landing inside the period despite a `due_date`
  outside it -- the exact bug class B05.1 already fixed for
  `finance.cashflow()`. So the SQL here filters only on `snapshot_id`
  (a bound parameter) and fetches every matching row for that snapshot;
  the planned period's date window is then applied in Python by reusing
  `finance._occurrences()` (not a parallel reimplementation of the
  recurrence rule) to expand each row into its concrete occurrence dates
  before summing. The fixture is small (a handful of rows per snapshot),
  so this is a correctness choice, not a performance shortcut.
- **Float arithmetic is confined to `savings_rate`.** It is a ratio, never
  a money amount -- `AGENTS.md`'s "no float arithmetic on money" is about
  VND, not ratios; `net_cashflow`/`actual_expense`/`cash_outflow` stay
  pure-integer VND throughout. Metric `v1` preserves the legacy savings-rate
  clamp `[0, 1]` and returns `0.0` when income is zero. Metric `v2` reports
  `(income - expense) / income`, permits a negative result, and returns
  `None` for a zero denominator; comparisons then return a null delta if
  either side is undefined. Ledger transactions are already dated facts
  and are summed directly in the requested inclusive window.
- **Grouping is intentionally narrow.** `group_by` applies only to
  `actual_expense` on the authenticated ledger source, accepts `date` or
  `category`, and cannot be combined with `compare`. The returned integer
  VND groups use the same expense/refund predicates as the scalar metric,
  so their sum equals `value`, including an empty period or a negative net
  group after refunds.
- **`actual_expense` (source="ledger") filters by canonical `transaction_type`,
  not plain `direction`.** A `direction="expense"` row is not automatically
  consumption expense -- `internal_transfer` (either direction),
  `debt_principal_repayment`, and `paid_on_behalf` move cash but are excluded
  here; `refund` (`direction="income"`) nets *against* the period's expense
  instead of being ignored or double-counted as income. This is scoped to
  `actual_expense` only: `net_cashflow`/`savings_rate` still use plain
  `direction` and are unaffected by the new types (see
  `docs/architecture-intelligence-layers.md`'s metric table and
  `_matching_ledger_rows_by_type()` below). The netting is not floored at
  0 -- a period/category where refunds exceed matching expense can report a
  negative `actual_expense`; a committed `ledger_bill_splits` sidecar is the
  narrow exception for an ordinary expense row and subtracts its
  `receivable_vnd` exactly once, leaving the payer's share. This changes
  personal consumption only; `cash_outflow` still uses the full source
  amount. The refund netting is not floored at 0 (see HANDOFF.md).
- **`session_id` is trusted as already authenticated by the caller** --
  the same convention `repository.py`'s functions already use (they take
  `session_id` from `app.py`'s `current_session()` and never re-derive it).
  This module does not authenticate anything itself; a route wiring this
  up must derive `session_id` only from the authenticated session, never
  the request body, per `AGENTS.md`.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Engine, and_, select
from sqlalchemy.engine import Connection

from ..db_schema import (
    canonical_transaction_type_expression,
    cashflow_items,
    demo_datasets,
    financial_snapshots,
    ledger_bill_splits,
    ledger_extended_transaction_semantics,
    ledger_reconciliation_entries,
    ledger_transaction_semantics,
    ledger_transactions,
    sessions,
)
from ..finance import CashItem, _occurrences
from .ledger_policy import (
    gross_cash_outflow_contribution,
    personal_expense_contribution,
    recognized_income_contribution,
    reconciliation_metric_row,
)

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


class InvalidGroupingError(SemanticLayerError):
    """`group_by` is unsupported for this metric, source, or comparison."""


class LedgerDatasetNotFound(SemanticLayerError):
    """The session has no synthetic ledger dataset (mapped to HTTP 404)."""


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


def _load_metrics(
    path: Path = _METRICS_YAML_PATH,
) -> tuple[dict[str, MetricDefinition], frozenset[str], frozenset[str]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    planned_categories = frozenset(raw.get("known_categories", []))
    ledger_categories = frozenset(raw.get("ledger_categories", []))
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
    return definitions, planned_categories, ledger_categories


# Loaded once at import time (module docstring) -- Python's own import
# caching means re-importing this module elsewhere in the process reuses
# this same module object instead of re-reading the file, so this is not
# re-parsed per request.
_METRICS, _PLANNED_CATEGORIES, _LEDGER_CATEGORIES = _load_metrics()

_EXPLICIT_RANGE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}):(\d{4}-\d{2}-\d{2})$")
_MAX_MONTH_GROUPS = 120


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
    source: Literal["planned", "ledger"] = "planned"
    metric_version: Literal["v1", "v2"] = "v1"
    group_by: Literal["date", "category", "month"] | None = None


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    return first, last


def _check_period_syntax(value: str, label: str) -> None:
    """Syntax-only check (no `as_of` yet -- resolving `current_month`/
    `previous_month` into real dates needs the session's snapshot, fetched
    only after every validation in this function has already passed)."""
    if value in ("current_month", "previous_month"):
        return
    match = _EXPLICIT_RANGE_RE.match(value)
    if match is not None:
        try:
            start, end = date.fromisoformat(match.group(1)), date.fromisoformat(match.group(2))
        except ValueError as exc:
            raise InvalidPeriodError(f"{label} {value!r} contains an invalid calendar date") from exc
        if end < start:
            raise InvalidPeriodError(f"{label} end {end.isoformat()} precedes start {start.isoformat()}")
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
    metric: str,
    filters: dict[str, str],
    period: str,
    compare: str | None,
    source: Literal["planned", "ledger"],
    metric_version: Literal["v1", "v2"],
    group_by: Literal["date", "category", "month"] | None,
) -> MetricDefinition:
    """Domain-specific checks beyond plain shape/type: metric membership,
    per-metric filter allowlist, category enum, period/compare syntax.
    Called only after `_MetricRequestShape` has already accepted the raw
    shape, and always before any SQL runs."""
    definition = _METRICS.get(metric)
    if definition is None:
        raise UnknownMetricError(f"unknown metric {metric!r}; known: {sorted(_METRICS)}")
    if group_by is not None:
        if source != "ledger":
            raise InvalidGroupingError("group_by requires source='ledger'")
        if compare is not None:
            raise InvalidGroupingError("compare cannot be used with group_by")
        allowed_groupings = {
            "actual_expense": {"date", "category", "month"},
            "total_income": {"month"},
            "net_cashflow": {"month"},
        }
        if group_by not in allowed_groupings.get(metric, set()):
            allowed = sorted(allowed_groupings.get(metric, set()))
            raise InvalidGroupingError(
                f"group_by={group_by!r} is unsupported for metric={metric!r}; allowed: {allowed}"
            )

    allowed_filter_keys = set(definition.filters)
    unknown_keys = set(filters) - allowed_filter_keys
    if unknown_keys:
        raise UnknownFilterError(
            f"metric {metric!r} does not accept filter(s) {sorted(unknown_keys)}; "
            f"allowed: {sorted(allowed_filter_keys)}"
        )
    categories = _PLANNED_CATEGORIES if source == "planned" else _LEDGER_CATEGORIES
    if "category" in filters and filters["category"] not in categories:
        raise UnknownFilterError(
            f"unknown category {filters['category']!r} for source {source!r}; "
            f"known: {sorted(categories)}"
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
    value: int | float | None
    unit: Literal["vnd", "ratio"]
    metric_version: Literal["v1", "v2"]
    period: str
    period_start: str
    period_end: str
    filters: dict[str, str]
    compare_period: str | None = None
    compare_value: int | float | None = None
    delta: int | float | None = None
    source: Literal["planned", "ledger"] = "planned"
    basis: Literal["synthetic"] | None = None
    seed_version: str | None = None
    history_scope: Literal["seed_only", "seed_plus_confirmed_reconciliation"] | None = None
    group_by: Literal["date", "category", "month"] | None = None
    groups: tuple[MetricGroup, ...] | None = None


@dataclass(frozen=True)
class MetricGroup:
    key: str
    value: int


def _compute(
    definition: MetricDefinition,
    rows: list,
    *,
    category: str | None,
    period_start: date,
    period_end: date,
    metric_version: Literal["v1", "v2"],
) -> int | float | None:
    if definition.name == "total_income":
        return _sum_amount(
            rows, kind="income", period_start=period_start, period_end=period_end, category=None
        )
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
    if definition.name == "cash_outflow":
        return _sum_amount(
            rows, kind="expense", period_start=period_start, period_end=period_end, category=None
        )
    if definition.name == "savings_rate":
        income = _sum_amount(
            rows, kind="income", period_start=period_start, period_end=period_end, category=None
        )
        expense = _sum_amount(
            rows, kind="expense", period_start=period_start, period_end=period_end, category=None
        )
        if income == 0:
            return 0.0 if metric_version == "v1" else None
        rate = (income - expense) / income
        return max(0.0, min(1.0, rate)) if metric_version == "v1" else rate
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


def _ledger_dataset(connection: Connection, session_id: str):
    """Resolve the unique dataset owned by this session; never accept IDs
    from a request or model. A legacy session without mock history gets a
    typed error so the API can distinguish it from invalid metric input.
    """
    dataset = connection.execute(
        select(
            demo_datasets.c.id,
            demo_datasets.c.basis,
            demo_datasets.c.seed_version,
            demo_datasets.c.as_of_date,
        ).where(demo_datasets.c.session_id == session_id)
    ).first()
    if dataset is None:
        raise LedgerDatasetNotFound("ledger history is not available for this session")
    return dataset


def _sum_ledger_amount(
    rows: list,
    *,
    direction: Literal["income", "expense"],
    period_start: date,
    period_end: date,
    category: str | None,
) -> int:
    """Sum transaction amounts in integer VND for an inclusive date window
    and optional normalized category.
    """
    return sum(
        int(row.amount_vnd)
        for row in _matching_ledger_rows(
            rows,
            direction=direction,
            period_start=period_start,
            period_end=period_end,
            category=category,
        )
    )


def _matching_ledger_rows(
    rows: list,
    *,
    direction: Literal["income", "expense"],
    period_start: date,
    period_end: date,
    category: str | None,
) -> list:
    """Apply the exact date/direction/category predicate used by aggregation."""
    return [
        row
        for row in rows
        if row.direction == direction
        and period_start <= row.transaction_date <= period_end
        and (category is None or row.category == category)
    ]


# `actual_expense` must filter by canonical business `transaction_type`, not
# just `direction` -- a row moving cash out (`direction="expense"`) is not
# necessarily consumption expense (`internal_transfer`, a bucket move, and
# `debt_principal_repayment`/`paid_on_behalf` are not), and a `refund`
# (`direction="income"`) nets *against* expense rather than counting as
# unrelated income for this metric. See docs/architecture-intelligence-layers.md
# ("Grain giao dịch và hợp đồng canonical") and docs/api-contract.md ("Loại
# giao dịch nội bộ của ledger") for the business rule this encodes.
# `net_cashflow` includes real cash movement from refunds, paid-on-behalf,
# debt principal, and receivable collections, while excluding internal
# transfer legs. `savings_rate` uses declared income types and net
# consumption expense, so collections and refunds never inflate its income
# denominator.
def _matching_ledger_rows_by_type(
    rows: list,
    *,
    transaction_type: str,
    period_start: date,
    period_end: date,
    category: str | None,
) -> list:
    """Apply the exact date/transaction_type/category predicate for `actual_expense`."""
    return [
        row
        for row in rows
        if row.transaction_type == transaction_type
        and period_start <= row.transaction_date <= period_end
        and (category is None or row.category == category)
    ]


def _ledger_income_total(rows: list, *, period_start: date, period_end: date) -> int:
    """Sum recognized income only; refunds, receivables, and transfers are not income."""
    return sum(
        recognized_income_contribution(row.transaction_type, row.amount_vnd)
        for row in rows
        if period_start <= row.transaction_date <= period_end
    )


def _ledger_actual_expense_total(
    rows: list,
    *,
    category: str | None,
    period_start: date,
    period_end: date,
) -> int:
    return sum(
        personal_expense_contribution(
            row.transaction_type,
            row.amount_vnd,
            bill_receivable_vnd=getattr(row, "bill_receivable_vnd", None),
        )
        for row in rows
        if period_start <= row.transaction_date <= period_end
        and (category is None or row.category == category)
    )


def _compute_ledger(
    definition: MetricDefinition,
    rows: list,
    *,
    category: str | None,
    period_start: date,
    period_end: date,
    metric_version: Literal["v1", "v2"],
) -> int | float | None:
    if definition.name == "total_income":
        return _ledger_income_total(rows, period_start=period_start, period_end=period_end)
    if definition.name == "net_cashflow":
        return sum(
            int(row.amount_vnd) if row.direction == "income" else -int(row.amount_vnd)
            for row in rows
            if row.transaction_type != "internal_transfer"
            and period_start <= row.transaction_date <= period_end
        )
    if definition.name == "actual_expense":
        # `internal_transfer`, `debt_principal_repayment`, and
        # `paid_on_behalf` rows are excluded simply by not matching either
        # `transaction_type` filter above -- they are never summed in here.
        return _ledger_actual_expense_total(
            rows,
            category=category,
            period_start=period_start,
            period_end=period_end,
        )
    if definition.name == "cash_outflow":
        # Gross external outflow includes debt principal and paid-on-behalf;
        # a refund is incoming cash and does not rewrite gross outflow.
        return sum(
            gross_cash_outflow_contribution(
                row.direction,
                row.transaction_type,
                row.amount_vnd,
            )
            for row in rows
            if period_start <= row.transaction_date <= period_end
        )
    if definition.name == "savings_rate":
        income = sum(
            recognized_income_contribution(row.transaction_type, row.amount_vnd)
            for row in rows
            if period_start <= row.transaction_date <= period_end
        )
        expense = _ledger_actual_expense_total(
            rows,
            category=None,
            period_start=period_start,
            period_end=period_end,
        )
        if income == 0:
            return 0.0 if metric_version == "v1" else None
        rate = (income - expense) / income
        return max(0.0, min(1.0, rate)) if metric_version == "v1" else rate
    raise UnknownMetricError(f"unknown metric {definition.name!r}")  # unreachable: _METRICS-sourced


def _group_ledger_expenses(
    rows: list,
    *,
    period_start: date,
    period_end: date,
    category: str | None,
    group_by: Literal["date", "category"],
) -> tuple[MetricGroup, ...]:
    """Group matching, net-of-refund `actual_expense` by a validated dimension.

    Uses the same `transaction_type`-based filter as `_compute_ledger`'s
    `actual_expense` branch (not the plain `direction` filter other metrics
    use) so `sum(group.value for group in groups) == value` keeps holding --
    see `query_metric()`'s own invariant and docs/api-contract.md's "Tổng các
    nhóm bằng `value`" contract line. A refund is subtracted from whichever
    group (date or category) it falls into; this is not floored at 0, so a
    period/category where refunds exceed matching expense can report a
    negative group total -- see HANDOFF.md for why this was left unclamped.
    """
    totals: dict[str, int] = {}
    for row in rows:
        if (
            row.transaction_type not in {"expense", "refund"}
            or not period_start <= row.transaction_date <= period_end
            or (category is not None and row.category != category)
        ):
            continue
        key = row.transaction_date.isoformat() if group_by == "date" else row.category
        contribution = personal_expense_contribution(
            row.transaction_type,
            row.amount_vnd,
            bill_receivable_vnd=getattr(row, "bill_receivable_vnd", None),
        )
        totals[key] = totals.get(key, 0) + contribution
    return tuple(MetricGroup(key=key, value=totals[key]) for key in sorted(totals))


def _month_bucket_keys(period_start: date, period_end: date) -> tuple[str, ...]:
    """Return each calendar month touched by the inclusive range.

    Integer month arithmetic avoids incrementing a date past ``9999-12``.
    The caller enforces the 120-bucket bound before materializing this tuple.
    """
    first_index = period_start.year * 12 + period_start.month - 1
    last_index = period_end.year * 12 + period_end.month - 1
    return tuple(
        f"{index // 12:04d}-{index % 12 + 1:02d}"
        for index in range(first_index, last_index + 1)
    )


def _group_monthly_ledger_metric(
    definition: MetricDefinition,
    rows: list,
    *,
    period_start: date,
    period_end: date,
    category: str | None,
) -> tuple[MetricGroup, ...]:
    """Group recognized income or personal expense by month, zero-filling.

    The row predicates match the scalar metric for each supported metric, so
    group totals equal the scalar across partial months, empty months, refunds,
    and bill-split payer shares.
    """
    totals = {key: 0 for key in _month_bucket_keys(period_start, period_end)}
    if definition.name == "total_income":
        for row in rows:
            if not period_start <= row.transaction_date <= period_end:
                continue
            key = row.transaction_date.isoformat()[:7]
            totals[key] += recognized_income_contribution(row.transaction_type, row.amount_vnd)
    elif definition.name == "actual_expense":
        for row in rows:
            if category is not None and row.category != category:
                continue
            if not period_start <= row.transaction_date <= period_end:
                continue
            key = row.transaction_date.isoformat()[:7]
            totals[key] += personal_expense_contribution(
                row.transaction_type,
                row.amount_vnd,
                bill_receivable_vnd=getattr(row, "bill_receivable_vnd", None),
            )
    elif definition.name == "net_cashflow":
        # Same predicate as the scalar `net_cashflow`: income minus expense by plain direction,
        # internal-transfer legs excluded; a month can be negative.
        for row in rows:
            if row.transaction_type == "internal_transfer":
                continue
            if not period_start <= row.transaction_date <= period_end:
                continue
            key = row.transaction_date.isoformat()[:7]
            amount = int(row.amount_vnd)
            totals[key] += amount if row.direction == "income" else -amount
    else:  # pragma: no cover - request validation is the public guard.
        raise InvalidGroupingError(f"monthly grouping is unsupported for {definition.name!r}")
    return tuple(MetricGroup(key=key, value=value) for key, value in totals.items())


def query_metric(
    engine_or_connection: Engine | Connection,
    session_id: str,
    metric: str,
    filters: dict[str, str],
    period: str,
    compare: str | None = None,
    *,
    source: Literal["planned", "ledger"] = "planned",
    metric_version: Literal["v1", "v2"] = "v1",
    group_by: Literal["date", "category", "month"] | None = None,
) -> MetricResult:
    """The L3 registry's one public entry point (IL01.2).

    Validates shape (Pydantic, `_MetricRequestShape`) then domain rules
    (`_validate_request`) *before* any SQL runs, resolves the caller's
    current snapshot, and computes from either its declared `cashflow_items`
    (`source="planned"`, the compatibility default) or this session's
    synthetic ledger rows (`source="ledger"`). Both sources use
    parameterized SQLAlchemy `select()` statements. Ledger date/category
    filters are applied in Python, and ledger results carry their synthetic
    basis and seed version; they never fall back to planned cashflow.

    Accepts either an `Engine` (opens and closes its own connection) or an
    already-open `Connection` (reused as-is, never closed here) -- the same
    flexibility `repository.py`'s functions give their callers. This is
    read-only and never needs to share a caller's write transaction, and
    never writes to `financial_snapshots`/`cashflow_items`/any other table.

    Raises a `SemanticLayerError` subclass (itself a `ValueError`) for any
    malformed/unknown `metric`/`filters`/`period`/`compare`/`source`, an
    unknown `session_id`, or a missing ledger dataset -- never silently
    ignores bad input.
    """
    try:
        shape = _MetricRequestShape(
            metric=metric,
            filters=filters,
            period=period,
            compare=compare,
            source=source,
            metric_version=metric_version,
            group_by=group_by,
        )
    except ValidationError as exc:
        raise SemanticLayerError(f"malformed query_metric request: {exc}") from exc

    definition = _validate_request(
        shape.metric,
        shape.filters,
        shape.period,
        shape.compare,
        shape.source,
        shape.metric_version,
        shape.group_by,
    )

    def _run(connection: Connection) -> MetricResult:
        snapshot_id, as_of = _current_snapshot(connection, session_id)
        period_start, period_end = _resolve_period(shape.period, as_of)
        if shape.group_by == "month":
            month_count = (
                (period_end.year - period_start.year) * 12
                + period_end.month
                - period_start.month
                + 1
            )
            if month_count > _MAX_MONTH_GROUPS:
                raise InvalidGroupingError(
                    f"monthly grouping supports at most {_MAX_MONTH_GROUPS} calendar months"
                )
        category = shape.filters.get("category")
        basis = seed_version = None
        overlay_dates: tuple[date, ...] = ()
        if shape.source == "planned":
            rows = connection.execute(
                select(
                    cashflow_items.c.kind,
                    cashflow_items.c.amount_vnd,
                    cashflow_items.c.due_date,
                    cashflow_items.c.recurrence,
                    cashflow_items.c.label,
                ).where(cashflow_items.c.snapshot_id == snapshot_id)
            ).all()
            compute = _compute
        else:
            dataset = _ledger_dataset(connection, session_id)
            basis = dataset.basis
            seed_version = dataset.seed_version
            rows = connection.execute(
                select(
                    ledger_transactions.c.direction,
                    ledger_transactions.c.amount_vnd,
                    ledger_transactions.c.transaction_date,
                    ledger_transactions.c.category,
                    canonical_transaction_type_expression().label("transaction_type"),
                    ledger_bill_splits.c.receivable_vnd.label("bill_receivable_vnd"),
                )
                .select_from(
                    ledger_transactions.outerjoin(
                        ledger_transaction_semantics,
                        ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
                    ).outerjoin(
                        ledger_extended_transaction_semantics,
                        ledger_extended_transaction_semantics.c.transaction_id
                        == ledger_transactions.c.id,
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
                    ledger_transactions.c.dataset_id == dataset.id,
                    ledger_transactions.c.transaction_date <= as_of,
                    ledger_transactions.c.transaction_date < dataset.as_of_date,
                )
            ).all()
            overlay_rows = connection.execute(
                select(
                    ledger_reconciliation_entries.c.transaction_date,
                    ledger_reconciliation_entries.c.direction,
                    ledger_reconciliation_entries.c.amount_vnd,
                    ledger_reconciliation_entries.c.category,
                ).where(
                    ledger_reconciliation_entries.c.session_id == session_id,
                    ledger_reconciliation_entries.c.dataset_id == dataset.id,
                    ledger_reconciliation_entries.c.transaction_date <= as_of,
                    ledger_reconciliation_entries.c.transaction_date < dataset.as_of_date,
                )
            ).all()
            overlay_dates = tuple(row.transaction_date for row in overlay_rows)
            rows.extend(
                reconciliation_metric_row(
                    transaction_date=row.transaction_date,
                    direction=row.direction,
                    amount_vnd=row.amount_vnd,
                    category=row.category,
                )
                for row in overlay_rows
            )
            compute = _compute_ledger

        groups = None
        if shape.group_by is not None:
            if shape.group_by == "month":
                groups = _group_monthly_ledger_metric(
                    definition,
                    rows,
                    period_start=period_start,
                    period_end=period_end,
                    category=category,
                )
            else:
                groups = _group_ledger_expenses(
                    rows,
                    period_start=period_start,
                    period_end=period_end,
                    category=category,
                    group_by=shape.group_by,
                )
            value = sum(group.value for group in groups)
        else:
            value = compute(
                definition,
                rows,
                category=category,
                period_start=period_start,
                period_end=period_end,
                metric_version=shape.metric_version,
            )

        compare_period = compare_value = delta = None
        history_scope = None
        if shape.compare is not None:
            cmp_start, cmp_end = _resolve_period(shape.compare, as_of)
            compare_value = compute(
                definition,
                rows,
                category=category,
                period_start=cmp_start,
                period_end=cmp_end,
                metric_version=shape.metric_version,
            )
            compare_period = shape.compare
            delta = value - compare_value if value is not None and compare_value is not None else None

        if shape.source == "ledger":
            scope_ranges = [(period_start, period_end)]
            if shape.compare is not None:
                scope_ranges.append((cmp_start, cmp_end))
            includes_confirmed_rows = any(
                start <= overlay_date <= end
                for overlay_date in overlay_dates
                for start, end in scope_ranges
            )
            history_scope = (
                "seed_plus_confirmed_reconciliation"
                if includes_confirmed_rows
                else "seed_only"
            )

        return MetricResult(
            session_id=session_id,
            snapshot_id=snapshot_id,
            metric=definition.name,
            value=value,
            unit=definition.unit,
            metric_version=shape.metric_version,
            period=shape.period,
            period_start=period_start.isoformat(),
            period_end=period_end.isoformat(),
            filters=dict(shape.filters),
            compare_period=compare_period,
            compare_value=compare_value,
            delta=delta,
            source=shape.source,
            basis=basis,
            seed_version=seed_version,
            history_scope=history_scope,
            group_by=shape.group_by,
            groups=groups,
        )

    if isinstance(engine_or_connection, Connection):
        return _run(engine_or_connection)
    with engine_or_connection.connect() as connection:
        return _run(connection)
