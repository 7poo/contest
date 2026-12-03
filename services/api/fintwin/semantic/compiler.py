"""Semantic compiler (AC6): a strict structured query in, one scoped SQLAlchemy Core select out.

A model (or any caller) names metrics, dimensions, filters, a period, an order and a limit from the
vocabulary in ``definitions.py``. It never writes SQL and never names a session, user, dataset or
snapshot: the scope predicate comes from a server-built :class:`QueryScope` and is always injected.

Every value that reaches SQL is a bound parameter of an already validated enum, date or int; no SQL
text is built with string formatting. The row source is the same one the legacy registry reads:
seed ledger rows (with canonical type fallback and the confirmed bill-split receivable) plus
confirmed reconciliation rows typed by ``infer_legacy_transaction_type``'s rule.

Design notes:

- Each base metric is ``SUM(CASE ...)`` over its contribution table; derived metrics are computed
  after aggregation with ``Decimal`` (see ``definitions.py``).
- A month-only grouping is zero-filled like the registry's; sorting and limiting then happen after
  the fill (and for a derived metric), because an empty month is a real ``0`` that can outrank a
  negative month. Other groupings contain only groups that have a matching row, as in the registry.
- ``month``/``date`` keys use a dialect-aware expression without bind parameters: ``to_char`` on
  PostgreSQL, ``substr(CAST(.. AS VARCHAR))`` elsewhere. Using bind parameters inside a grouped
  expression would break PostgreSQL's GROUP BY matching.
- ``current_month`` is clamped to the end of the ledger coverage and flagged ``partial_period``
  rather than failing as not covered; an explicit or other relative period must be fully covered.
"""

from __future__ import annotations

import calendar
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import (
    BigInteger,
    String,
    and_,
    case,
    func,
    literal,
    or_,
    select,
    union_all,
)
from sqlalchemy.engine import Connection
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql import ColumnElement, Select
from sqlalchemy.sql.expression import FunctionElement

from ..agent.read_tools import bind_authenticated_read_context
from ..db_schema import (
    LEDGER_INCOME_CATEGORY_TYPES,
    canonical_transaction_type_expression,
    financial_snapshots,
    ledger_bill_splits,
    ledger_extended_transaction_semantics,
    ledger_reconciliation_entries,
    ledger_transaction_semantics,
    ledger_transactions,
)
from . import definitions as defs
from .query import _checked_dataset, _source_provenance, _validate_coverage
from .registry import _month_bucket_keys

HARD_ROW_CAP = 400

MetricName = Literal[defs.METRIC_NAMES]  # type: ignore[valid-type]
DimensionName = Literal[defs.DIMENSION_NAMES]  # type: ignore[valid-type]
CategoryCode = Literal[defs.CATEGORY_CODES]  # type: ignore[valid-type]
DirectionCode = Literal[defs.DIRECTIONS]  # type: ignore[valid-type]
TransactionTypeCode = Literal[defs.TRANSACTION_TYPE_CODES]  # type: ignore[valid-type]
RelativePeriod = Literal[defs.RELATIVE_PERIODS]  # type: ignore[valid-type]


class UnsupportedCombination(ValueError):
    """The query is well formed but the definitions do not allow this combination."""


# --- structured query -----------------------------------------------------------------------


def _canonical_date(value: str) -> str:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("dates must use canonical YYYY-MM-DD format") from exc
    if parsed.isoformat() != value:
        raise ValueError("dates must use canonical YYYY-MM-DD format")
    return value


def _months_touched(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month + 1


class ExplicitRange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    start_date: str
    end_date: str

    _canonical = field_validator("start_date", "end_date")(_canonical_date)

    @model_validator(mode="after")
    def _ordered_and_bounded(self) -> ExplicitRange:
        start, end = date.fromisoformat(self.start_date), date.fromisoformat(self.end_date)
        if end < start:
            raise ValueError("end_date must be on or after start_date")
        if _months_touched(start, end) > defs.MAX_RANGE_MONTHS:
            raise ValueError(f"a range may touch at most {defs.MAX_RANGE_MONTHS} calendar months")
        return self


class RelativeRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    relative: RelativePeriod
    months: int | None = Field(default=None, ge=1, le=defs.MAX_RELATIVE_MONTHS, strict=True)

    @model_validator(mode="after")
    def _months_only_for_last_complete(self) -> RelativeRange:
        if self.months is not None and self.relative != "last_complete_months":
            raise ValueError("months applies only to last_complete_months")
        return self


class QueryFilters(BaseModel):
    """Row filters; each is a list of allowed values, ``None`` means no filter."""

    model_config = ConfigDict(extra="forbid")

    category: list[CategoryCode] | None = Field(default=None, min_length=1, max_length=len(defs.CATEGORY_CODES))
    direction: list[DirectionCode] | None = Field(default=None, min_length=1, max_length=2)
    transaction_type: list[TransactionTypeCode] | None = Field(
        default=None, min_length=1, max_length=len(defs.TRANSACTION_TYPE_CODES)
    )

    def active(self) -> dict[str, tuple[str, ...]]:
        return {
            name: tuple(sorted(set(values)))
            for name in defs.FILTER_NAMES
            if (values := getattr(self, name)) is not None
        }


class OrderBy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: MetricName
    direction: Literal["asc", "desc"] = "desc"


class StructuredQuery(BaseModel):
    """The only shape a model may send. No session, user, dataset or snapshot field exists."""

    model_config = ConfigDict(extra="forbid")

    metrics: list[MetricName] = Field(min_length=1, max_length=defs.MAX_METRICS)
    dimensions: list[DimensionName] = Field(default_factory=list, max_length=defs.MAX_DIMENSIONS)
    filters: QueryFilters = Field(default_factory=QueryFilters)
    time_range: ExplicitRange | RelativeRange
    order_by: OrderBy | None = None
    limit: int | None = Field(default=None, ge=1, le=defs.MAX_LIMIT, strict=True)

    @model_validator(mode="after")
    def _shape_rules(self) -> StructuredQuery:
        if len(set(self.metrics)) != len(self.metrics):
            raise ValueError("metrics must not repeat")
        if len(set(self.dimensions)) != len(self.dimensions):
            raise ValueError("dimensions must not repeat")
        if self.order_by is not None and self.order_by.metric not in self.metrics:
            raise ValueError("order_by.metric must be one of the selected metrics")
        return self


# --- scope ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class QueryScope:
    """Server-built, never model-provided: who and which data a compiled query may read."""

    session_id: str
    snapshot_id: str
    dataset_id: str
    as_of: date
    dataset_as_of: date
    history_start: date
    covered_end: date
    dataset: Any = None  # the demo_datasets row, kept for provenance


def build_scope(connection: Connection, *, session_id: str, snapshot_id: str) -> QueryScope:
    """Resolve the session's dataset exactly as the legacy semantic query does.

    ``_checked_dataset`` re-checks that the snapshot is current and owned by the session
    (raising the read-tool errors the registry already maps) and computes ledger coverage.
    """
    _context, dataset, covered_end = _checked_dataset(
        connection, session_id=session_id, snapshot_id=snapshot_id
    )
    as_of = connection.execute(
        select(financial_snapshots.c.as_of_date).where(
            financial_snapshots.c.id == snapshot_id,
            financial_snapshots.c.session_id == session_id,
        )
    ).scalar_one()
    return QueryScope(
        session_id=session_id,
        snapshot_id=snapshot_id,
        dataset_id=dataset.id,
        as_of=as_of,
        dataset_as_of=dataset.as_of_date,
        history_start=dataset.history_start,
        covered_end=covered_end,
        dataset=dataset,
    )


# --- dialect-aware date keys ----------------------------------------------------------------


class _IsoKey(FunctionElement):
    """``YYYY-MM`` or ``YYYY-MM-DD`` text of a date column, without bind parameters."""

    type = String()
    inherit_cache = True

    def __init__(self, column: ColumnElement, length: int) -> None:
        super().__init__(column)
        self.length = length


@compiles(_IsoKey)
def _iso_key_default(element: _IsoKey, compiler, **kw) -> str:
    inner = compiler.process(element.clauses.clauses[0], **kw)
    if element.length == 10:
        return f"CAST({inner} AS VARCHAR)"
    return f"substr(CAST({inner} AS VARCHAR), 1, {element.length})"


@compiles(_IsoKey, "postgresql")
def _iso_key_postgresql(element: _IsoKey, compiler, **kw) -> str:
    inner = compiler.process(element.clauses.clauses[0], **kw)
    pattern = "YYYY-MM-DD" if element.length == 10 else "YYYY-MM"
    return f"to_char({inner}, '{pattern}')"


# --- row source -----------------------------------------------------------------------------


def _ledger_rows(scope: QueryScope):
    """Seed rows plus confirmed reconciliation rows, scoped and cut off like the registry."""
    seed = (
        select(
            ledger_transactions.c.transaction_date.label("transaction_date"),
            ledger_transactions.c.direction.label("direction"),
            ledger_transactions.c.amount_vnd.label("amount_vnd"),
            ledger_transactions.c.category.label("category"),
            func.coalesce(canonical_transaction_type_expression(), defs.UNKNOWN_TRANSACTION_TYPE).label(
                "transaction_type"
            ),
            func.coalesce(ledger_bill_splits.c.receivable_vnd, 0).label("bill_receivable_vnd"),
        )
        .select_from(
            ledger_transactions.outerjoin(
                ledger_transaction_semantics,
                ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
            )
            .outerjoin(
                ledger_extended_transaction_semantics,
                ledger_extended_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
            )
            .outerjoin(
                ledger_bill_splits,
                and_(
                    ledger_bill_splits.c.session_id == ledger_transactions.c.session_id,
                    ledger_bill_splits.c.dataset_id == ledger_transactions.c.dataset_id,
                    ledger_bill_splits.c.source_row_key == ledger_transactions.c.row_key,
                ),
            )
        )
        .where(
            ledger_transactions.c.session_id == scope.session_id,
            ledger_transactions.c.dataset_id == scope.dataset_id,
            ledger_transactions.c.transaction_date <= scope.as_of,
            ledger_transactions.c.transaction_date < scope.dataset_as_of,
        )
    )
    overlay_type = case(
        (
            ledger_reconciliation_entries.c.direction == "income",
            case(
                LEDGER_INCOME_CATEGORY_TYPES,
                value=ledger_reconciliation_entries.c.category,
                else_=defs.UNKNOWN_TRANSACTION_TYPE,
            ),
        ),
        else_="expense",
    )
    overlay = select(
        ledger_reconciliation_entries.c.transaction_date,
        ledger_reconciliation_entries.c.direction,
        ledger_reconciliation_entries.c.amount_vnd,
        ledger_reconciliation_entries.c.category,
        overlay_type.label("transaction_type"),
        literal(0, BigInteger).label("bill_receivable_vnd"),
    ).where(
        ledger_reconciliation_entries.c.session_id == scope.session_id,
        ledger_reconciliation_entries.c.dataset_id == scope.dataset_id,
        ledger_reconciliation_entries.c.transaction_date <= scope.as_of,
        ledger_reconciliation_entries.c.transaction_date < scope.dataset_as_of,
    )
    return union_all(seed, overlay).subquery("ledger_rows")


# --- period resolution ----------------------------------------------------------------------


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _shift_month_start(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def resolve_time_range(time_range: ExplicitRange | RelativeRange, scope: QueryScope) -> tuple[date, date, bool]:
    """``(start, end, partial)`` against the snapshot ``as_of``; only ``current_month`` can be partial."""
    if isinstance(time_range, ExplicitRange):
        return date.fromisoformat(time_range.start_date), date.fromisoformat(time_range.end_date), False
    as_of_month = date(scope.as_of.year, scope.as_of.month, 1)
    if time_range.relative == "current_month":
        start, end = _month_bounds(as_of_month.year, as_of_month.month)
        if end > scope.covered_end:
            return start, max(min(end, scope.covered_end), start), True
        return start, end, False
    if time_range.relative == "previous_month":
        previous = _shift_month_start(as_of_month, -1)
        return (*_month_bounds(previous.year, previous.month), False)
    months = time_range.months or 1
    first = _shift_month_start(as_of_month, -months)
    last = _shift_month_start(as_of_month, -1)
    return first, _month_bounds(last.year, last.month)[1], False


@dataclass(frozen=True)
class _CoverageBounds:
    history_start: date


# --- compile --------------------------------------------------------------------------------


@dataclass(frozen=True)
class CompiledQuery:
    statement: Select
    query: StructuredQuery
    period_start: date
    period_end: date
    partial_period: bool
    base_metrics: tuple[str, ...]
    month_keys: tuple[str, ...] | None  # set when a month-only grouping is zero-filled
    python_order: bool  # order/limit applied after the fill or the derived formula
    sql_limit: int | None


def validate_combination(query: StructuredQuery) -> None:
    """Check metric x dimension x filter x ordering against the definitions."""
    for name in query.metrics:
        definition = defs.METRICS[name]
        for dimension in query.dimensions:
            if dimension not in definition.dimensions:
                raise UnsupportedCombination(f"{name} cannot be grouped by {dimension}")
        for filter_name in query.filters.active():
            if filter_name not in definition.filters:
                raise UnsupportedCombination(f"{name} does not accept the {filter_name} filter")
    if not query.dimensions and (query.order_by is not None or query.limit is not None):
        raise UnsupportedCombination("order_by and limit need at least one dimension")


def _dimension_expression(name: str, rows) -> ColumnElement:
    if name == "month":
        return _IsoKey(rows.c.transaction_date, 7)
    if name == "date":
        return _IsoKey(rows.c.transaction_date, 10)
    return rows.c[name]


def _rule_condition(rule: defs.ContributionRule, rows) -> ColumnElement[bool]:
    parts: list[ColumnElement[bool]] = []
    if rule.direction is not None:
        parts.append(rows.c.direction == rule.direction)
    if rule.transaction_types is not None:
        parts.append(rows.c.transaction_type.in_(sorted(rule.transaction_types)))
    if rule.exclude_transaction_types:
        parts.append(rows.c.transaction_type.not_in(sorted(rule.exclude_transaction_types)))
    return and_(*parts) if parts else literal(True)


def _metric_sum(definition: defs.MetricDefinition, rows) -> ColumnElement:
    whens = []
    for rule in definition.rules:
        amount = rows.c.amount_vnd - rows.c.bill_receivable_vnd if rule.deduct_bill_receivable else rows.c.amount_vnd
        whens.append((_rule_condition(rule, rows), amount if rule.sign > 0 else -amount))
    return func.coalesce(func.sum(case(*whens, else_=0)), 0)


def compile_query(query: StructuredQuery, scope: QueryScope) -> CompiledQuery:
    """Validate against the definitions and the scope's coverage, then build the select."""
    validate_combination(query)
    start, end, partial = resolve_time_range(query.time_range, scope)
    _validate_coverage(
        start,
        end,
        dataset=_CoverageBounds(scope.history_start),
        covered_end=scope.covered_end,
    )
    rows = _ledger_rows(scope)
    base = defs.base_metrics_needed(tuple(query.metrics))
    dimension_columns = [_dimension_expression(name, rows).label(f"d_{name}") for name in query.dimensions]
    metric_columns = [_metric_sum(defs.METRICS[name], rows).label(f"m_{name}") for name in base]

    predicates: list[ColumnElement[bool]] = [
        rows.c.transaction_date >= start,
        rows.c.transaction_date <= end,
    ]
    for filter_name, values in query.filters.active().items():
        predicates.append(rows.c[filter_name].in_(values))
    # A group exists only if some selected metric has a contributing row (registry behaviour).
    relevant = [
        _rule_condition(rule, rows)
        for name in base
        for rule in defs.METRICS[name].rules
    ]
    predicates.append(or_(*relevant))

    statement = select(*dimension_columns, *metric_columns).select_from(rows).where(*predicates)
    month_keys = None
    derived_order = False
    if query.dimensions:
        statement = statement.group_by(*dimension_columns)
        if query.dimensions == ["month"]:
            month_keys = _month_bucket_keys(start, end)
        if query.order_by is not None:
            derived_order = defs.METRICS[query.order_by.metric].derived is not None
    python_order = bool(query.dimensions) and (month_keys is not None or derived_order)

    ordering: list[ColumnElement] = []
    if query.order_by is not None and not python_order:
        metric_column = next(column for column in metric_columns if column.name == f"m_{query.order_by.metric}")
        ordering.append(metric_column.desc() if query.order_by.direction == "desc" else metric_column.asc())
    ordering.extend(dimension_columns)
    if ordering:
        statement = statement.order_by(*ordering)

    sql_limit = None
    if query.dimensions and not python_order:
        sql_limit = query.limit if query.limit is not None else HARD_ROW_CAP + 1
        statement = statement.limit(sql_limit)
    return CompiledQuery(
        statement=statement,
        query=query,
        period_start=start,
        period_end=end,
        partial_period=partial,
        base_metrics=base,
        month_keys=month_keys,
        python_order=python_order,
        sql_limit=sql_limit,
    )


compile = compile_query


# --- execute --------------------------------------------------------------------------------


@dataclass(frozen=True)
class ResultRow:
    metric: str
    group: Mapping[str, str]
    value: int | Decimal | None
    unit: str


@dataclass(frozen=True)
class CompilerResult:
    rows: tuple[ResultRow, ...]
    dimensions: tuple[str, ...]
    period_start: date
    period_end: date
    partial_period: bool
    truncated: bool
    provenance: dict[str, object]


def _sort_key(order_metric: str, direction: str, record: tuple[tuple[str, ...], Mapping[str, Any]]):
    keys, values = record
    value = values[order_metric]
    # None (an undefined ratio) always sorts last; ties break by group keys ascending.
    missing = value is None
    magnitude = Decimal(0) if missing else Decimal(value)
    return (missing, -magnitude if direction == "desc" else magnitude, keys)


def execute(query: StructuredQuery, scope: QueryScope, connection: Connection) -> CompilerResult:
    compiled = compile_query(query, scope)
    fetched = connection.execute(compiled.statement).all()
    dimensions = tuple(query.dimensions)
    base = compiled.base_metrics

    records: dict[tuple[str, ...], dict[str, Any]] = {}
    for row in fetched:
        mapping = row._mapping
        keys = tuple(str(mapping[f"d_{name}"]) for name in dimensions)
        records[keys] = {name: int(mapping[f"m_{name}"]) for name in base}
    if compiled.month_keys is not None:
        for key in compiled.month_keys:
            records.setdefault((key,), {name: 0 for name in base})

    for values in records.values():
        for name in query.metrics:
            derived = defs.METRICS[name].derived
            if derived is not None:
                values[name] = derived.compute({base_name: values[base_name] for base_name in derived.requires})

    ordered = list(records.items())
    truncated = False
    if compiled.python_order:
        if query.order_by is not None:
            order = query.order_by
            ordered.sort(key=lambda item: _sort_key(order.metric, order.direction, item))
        else:
            ordered.sort(key=lambda item: item[0])
    if compiled.python_order and query.limit is not None:
        ordered = ordered[: query.limit]
    if not compiled.python_order and dimensions and query.limit is None and len(fetched) > HARD_ROW_CAP:
        ordered = ordered[:HARD_ROW_CAP]
        truncated = True

    result_rows = tuple(
        ResultRow(
            metric=name,
            group=dict(zip(dimensions, keys, strict=True)),
            value=values[name],
            unit=defs.METRICS[name].unit,
        )
        for keys, values in ordered
        for name in query.metrics
    )

    overlay_in_period = connection.execute(
        select(func.count())
        .select_from(ledger_reconciliation_entries)
        .where(
            ledger_reconciliation_entries.c.session_id == scope.session_id,
            ledger_reconciliation_entries.c.dataset_id == scope.dataset_id,
            ledger_reconciliation_entries.c.transaction_date >= compiled.period_start,
            ledger_reconciliation_entries.c.transaction_date <= compiled.period_end,
        )
    ).scalar_one()
    provenance = _source_provenance(
        snapshot_id=scope.snapshot_id,
        dataset=scope.dataset,
        includes_reconciliation=overlay_in_period > 0,
    )
    return CompilerResult(
        rows=result_rows,
        dimensions=dimensions,
        period_start=compiled.period_start,
        period_end=compiled.period_end,
        partial_period=compiled.partial_period,
        truncated=truncated,
        provenance=provenance,
    )


def execute_structured_query(
    connection: Connection,
    session_id: str,
    snapshot_id: str,
    query: StructuredQuery | Mapping[str, object],
) -> CompilerResult:
    """Authenticated entry point: scope from the caller's context, snapshot re-checked after."""
    parsed = query if isinstance(query, StructuredQuery) else StructuredQuery.model_validate(query)
    scope = build_scope(connection, session_id=session_id, snapshot_id=snapshot_id)
    result = execute(parsed, scope, connection)
    bind_authenticated_read_context(
        connection, authenticated_session_id=session_id, expected_snapshot_id=snapshot_id
    )
    return result


__all__ = [
    "CompiledQuery",
    "CompilerResult",
    "ExplicitRange",
    "OrderBy",
    "QueryFilters",
    "QueryScope",
    "RelativeRange",
    "ResultRow",
    "StructuredQuery",
    "UnsupportedCombination",
    "build_scope",
    "compile",
    "compile_query",
    "execute",
    "execute_structured_query",
    "resolve_time_range",
    "validate_combination",
]
