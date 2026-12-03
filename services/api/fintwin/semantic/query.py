"""Typed, session-scoped queries over the synthetic ledger.

This module is an internal server tool boundary. Its Pydantic shape contains
only allowlisted operations and filters; it never accepts SQL, a session ID,
or a snapshot ID from a model. Count/list results use one row per recorded
cash movement. In particular, an internal transfer has two ledger rows and
is counted as two movements unless a caller explicitly filters by direction.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import String, case, cast, func, literal, select, union_all
from sqlalchemy.engine import Connection

from ..agent.read_tools import (
    InvalidReadToolArguments,
    LedgerPeriodNotCovered,
    ReadContextError,
    ReadToolRegistry,
    StaleReadSnapshot,
    bind_authenticated_read_context,
)
from ..db_schema import (
    SUPPORTED_LEDGER_TRANSACTION_TYPES,
    canonical_transaction_type_expression,
    demo_datasets,
    financial_snapshots,
    ledger_extended_transaction_semantics,
    ledger_reconciliation_entries,
    ledger_transaction_semantics,
    ledger_transactions,
)
from ..ledger_forecast import (
    LEDGER_FORECAST_RECONCILIATION_SOURCE_TABLE,
    LEDGER_FORECAST_SOURCE_TABLE,
)
from .counterparty import DEFAULT_LIMIT as _COUNTERPARTY_DEFAULT_LIMIT
from .counterparty import rank_counterparties
from .registry import _LEDGER_CATEGORIES, LedgerDatasetNotFound

_METRIC_GROUPS = {
    "actual_expense": frozenset({"date", "category", "month"}),
    "total_income": frozenset({"month"}),
    "net_cashflow": frozenset({"month"}),
}


class SemanticQuery(BaseModel):
    """Strict query plan passed to :func:`execute_semantic_query`.

    `start_date` and `end_date` are required together for ledger scans and
    metrics. Forecasts use their server-defined latest-complete-month period.
    The `limit` is a hard upper bound for list results, never a request to
    paginate without bound.
    """

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    operation: Literal["count", "list", "metric", "forecast", "top_counterparties"]
    start_date: str | None = None
    end_date: str | None = None
    category: str | None = Field(default=None, min_length=1, max_length=32)
    direction: Literal["income", "expense"] | None = None
    transaction_type: str | None = Field(default=None, min_length=1, max_length=32)
    group_by: Literal["date", "category", "month"] | None = None
    metric: (
        Literal["net_cashflow", "actual_expense", "savings_rate", "cash_outflow", "total_income"]
        | None
    ) = None
    limit: int | None = Field(default=None, ge=1, le=20)
    order_by: Literal["date_desc", "amount_desc"] | None = None

    @field_validator("start_date", "end_date")
    @classmethod
    def _canonical_iso_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("dates must use canonical YYYY-MM-DD format") from exc
        if parsed.isoformat() != value:
            raise ValueError("dates must use canonical YYYY-MM-DD format")
        return value

    @field_validator("transaction_type")
    @classmethod
    def _canonical_transaction_type(cls, value: str | None) -> str | None:
        if value is not None and value not in SUPPORTED_LEDGER_TRANSACTION_TYPES:
            raise ValueError("transaction_type must be a canonical ledger transaction type")
        return value

    @model_validator(mode="after")
    def _validate_operation_fields(self) -> SemanticQuery:
        has_start = self.start_date is not None
        has_end = self.end_date is not None
        if has_start != has_end:
            raise ValueError("start_date and end_date must be supplied together")
        if self.operation in {"count", "list", "metric", "top_counterparties"} and not has_start:
            raise ValueError("start_date and end_date are required for this operation")
        if has_start and date.fromisoformat(self.end_date) < date.fromisoformat(self.start_date):
            raise ValueError("end_date must be on or after start_date")

        ranked_metric = (
            self.operation == "metric"
            and self.group_by is not None
            and self.order_by in (None, "amount_desc")
        )
        if self.order_by is not None and self.operation != "list" and not ranked_metric:
            raise ValueError(
                "order_by is supported only for operation='list' or a grouped metric ordered by amount_desc"
            )
        if self.operation == "top_counterparties":
            if any(
                value is not None
                for value in (self.metric, self.transaction_type, self.group_by)
            ):
                raise ValueError(
                    "top_counterparties accepts only dates, direction, category, and limit"
                )
            if self.category is not None and self.category not in _LEDGER_CATEGORIES:
                raise ValueError("category is not in the ledger category catalog")
        elif self.operation == "metric":
            if self.metric is None:
                raise ValueError("metric is required for operation='metric'")
            if self.limit is not None and self.group_by is None:
                raise ValueError("limit is supported for a metric only together with group_by")
            if self.direction is not None:
                raise ValueError("direction is supported only for count/list operations")
            if self.transaction_type is not None:
                raise ValueError("transaction_type is supported only for count/list operations")
            if self.category is not None and self.metric != "actual_expense":
                raise ValueError("category is supported only for actual_expense metrics")
            if self.group_by is not None and self.group_by not in _METRIC_GROUPS.get(
                self.metric, frozenset()
            ):
                raise ValueError("group_by is unsupported for this metric")
        elif self.operation in {"count", "list"}:
            if self.metric is not None:
                raise ValueError("metric is supported only for operation='metric'")
            if self.operation == "count" and self.limit is not None:
                raise ValueError("limit is supported only for operation='list'")
            if self.operation == "list" and self.group_by is not None:
                raise ValueError("group_by is supported only for count/metric operations")
        else:
            if any(
                value is not None
                for value in (
                    self.start_date,
                    self.end_date,
                    self.metric,
                    self.category,
                    self.direction,
                    self.transaction_type,
                    self.group_by,
                    self.limit,
                    self.order_by,
                )
            ):
                raise ValueError(
                    "forecast does not accept date, metric, filter, grouping, or limit fields"
                )
        return self


def _json_ready(value: object) -> object:
    """Convert the existing read-tool dataclasses to JSON-compatible values."""
    if is_dataclass(value):
        return _json_ready(asdict(value))
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_ready(item) for item in value]
    return value


def _query_model(query: SemanticQuery | Mapping[str, object]) -> SemanticQuery:
    try:
        return query if isinstance(query, SemanticQuery) else SemanticQuery.model_validate(query)
    except (ValidationError, TypeError) as exc:
        raise InvalidReadToolArguments("invalid semantic query arguments") from exc


def _movement_rows(context, dataset_id: str):
    """Build a scoped UNION ALL of seed movements and committed overlays."""
    seed_type = canonical_transaction_type_expression().label("type")
    seed_rows = (
        select(
            ledger_transactions.c.transaction_date.label("date"),
            ledger_transactions.c.category.label("category"),
            seed_type,
            ledger_transactions.c.direction.label("direction"),
            ledger_transactions.c.amount_vnd.label("amount_vnd"),
            literal(0).label("_source_order"),
            ledger_transactions.c.id.label("_stable_id"),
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
            ledger_transactions.c.session_id == context.session_id,
            ledger_transactions.c.dataset_id == dataset_id,
        )
    )

    reconciliation_type = case(
        (
            ledger_reconciliation_entries.c.direction == "income",
            case(
                (ledger_reconciliation_entries.c.category == "salary", "salary_income"),
                (ledger_reconciliation_entries.c.category == "freelance", "freelance_income"),
                (ledger_reconciliation_entries.c.category == "allowance", "allowance_income"),
                else_=None,
            ),
        ),
        (ledger_reconciliation_entries.c.direction == "expense", "expense"),
        else_=None,
    ).label("type")
    reconciliation_rows = select(
        ledger_reconciliation_entries.c.transaction_date.label("date"),
        ledger_reconciliation_entries.c.category.label("category"),
        reconciliation_type,
        ledger_reconciliation_entries.c.direction.label("direction"),
        ledger_reconciliation_entries.c.amount_vnd.label("amount_vnd"),
        literal(1).label("_source_order"),
        ledger_reconciliation_entries.c.id.label("_stable_id"),
    ).where(
        ledger_reconciliation_entries.c.session_id == context.session_id,
        ledger_reconciliation_entries.c.dataset_id == dataset_id,
    )
    return union_all(seed_rows, reconciliation_rows).subquery("ledger_movement_rows")


def _source_provenance(
    *,
    snapshot_id: str,
    dataset,
    includes_reconciliation: bool,
) -> dict[str, object]:
    history_scope = "seed_plus_confirmed_reconciliation" if includes_reconciliation else "seed_only"
    return {
        "source": "ledger",
        "source_table": (
            LEDGER_FORECAST_RECONCILIATION_SOURCE_TABLE
            if includes_reconciliation
            else LEDGER_FORECAST_SOURCE_TABLE
        ),
        "history_scope": history_scope,
        "basis": dataset.basis,
        "seed_version": dataset.seed_version,
        "ledger_snapshot_id": dataset.snapshot_id,
        "current_snapshot_id": snapshot_id,
        "manifest_history_start": dataset.history_start.isoformat(),
        "manifest_history_end": dataset.history_end.isoformat(),
        "count_grain": "ledger_movement_row",
        "transfer_policy": "each internal-transfer leg is counted as a separate movement",
    }


def _checked_dataset(connection: Connection, *, session_id: str, snapshot_id: str):
    context = bind_authenticated_read_context(
        connection,
        authenticated_session_id=session_id,
        expected_snapshot_id=snapshot_id,
    )
    dataset = (
        connection.execute(
            select(
                demo_datasets.c.id,
                demo_datasets.c.snapshot_id,
                demo_datasets.c.basis,
                demo_datasets.c.seed_version,
                demo_datasets.c.as_of_date,
                demo_datasets.c.history_start,
                demo_datasets.c.history_end,
            ).where(demo_datasets.c.session_id == session_id)
        )
        .mappings()
        .first()
    )
    if dataset is None:
        raise LedgerDatasetNotFound("session has no synthetic ledger dataset")
    current_snapshot = connection.execute(
        select(financial_snapshots.c.as_of_date).where(
            financial_snapshots.c.id == snapshot_id,
            financial_snapshots.c.session_id == session_id,
        )
    ).scalar_one_or_none()
    if current_snapshot is None:
        raise ReadContextError("snapshot is not owned by the authenticated session")
    seed_cutoff = dataset.as_of_date - timedelta(days=1)
    covered_end = min(dataset.history_end, seed_cutoff, current_snapshot)
    return context, dataset, covered_end


def _validate_coverage(
    start_date: date,
    end_date: date,
    *,
    dataset,
    covered_end: date,
) -> None:
    if start_date < dataset.history_start or end_date > covered_end:
        raise LedgerPeriodNotCovered(
            start_date,
            end_date,
            dataset.history_start,
            covered_end,
        )


def _base_filters(
    rows,
    *,
    start_date: date,
    end_date: date,
    category: str | None,
    direction: str | None,
    transaction_type: str | None,
):
    predicates = [rows.c.date >= start_date, rows.c.date <= end_date]
    if category is not None:
        if category not in _LEDGER_CATEGORIES:
            raise InvalidReadToolArguments("category is not in the ledger category catalog")
        predicates.append(rows.c.category == category)
    if direction is not None:
        predicates.append(rows.c.direction == direction)
    if transaction_type is not None:
        predicates.append(rows.c.type == transaction_type)
    return predicates


def execute_semantic_query(
    connection: Connection,
    session_id: str,
    snapshot_id: str,
    query: SemanticQuery | Mapping[str, object],
) -> dict[str, object]:
    """Execute an allowlisted query against the authenticated session ledger.

    The caller supplies session and snapshot IDs from its authenticated
    server context, never from model arguments. Count/list operations use
    parameterized SQLAlchemy Core selects over the seed ledger plus rows in
    `ledger_reconciliation_entries` (which contains confirmed entries only).
    Metric and forecast operations delegate to the shared five-metric
    `ReadToolRegistry` and keep its snapshot/provenance checks intact.
    """
    parsed = _query_model(query)
    if parsed.category is not None and parsed.category not in _LEDGER_CATEGORIES:
        raise InvalidReadToolArguments("category is not in the ledger category catalog")
    if (
        parsed.transaction_type is not None
        and parsed.transaction_type not in SUPPORTED_LEDGER_TRANSACTION_TYPES
    ):
        raise InvalidReadToolArguments("transaction_type is not in the ledger transaction type catalog")

    context, dataset, covered_end = _checked_dataset(
        connection, session_id=session_id, snapshot_id=snapshot_id
    )
    registry = ReadToolRegistry(context)

    if parsed.operation == "forecast":
        result = registry.execute(ReadToolRegistry.MONTHLY_FORECAST)
        bind_authenticated_read_context(
            connection,
            authenticated_session_id=session_id,
            expected_snapshot_id=snapshot_id,
        )
        return {"operation": "forecast", **_json_ready(result)}

    period_start = date.fromisoformat(parsed.start_date)
    period_end = date.fromisoformat(parsed.end_date)
    _validate_coverage(period_start, period_end, dataset=dataset, covered_end=covered_end)

    if parsed.operation == "metric":
        arguments: dict[str, object] = {
            "metric": parsed.metric,
            "source": "ledger",
            "period": f"{parsed.start_date}:{parsed.end_date}",
            "metric_version": "v2",
        }
        if parsed.category is not None:
            arguments["filters"] = {"category": parsed.category}
        if parsed.group_by is not None:
            arguments["group_by"] = parsed.group_by
        result = registry.execute(ReadToolRegistry.METRIC, arguments)
        groups = result.groups
        if groups is not None and parsed.order_by == "amount_desc":
            groups = tuple(sorted(groups, key=lambda group: (-group.value, group.key)))
        if groups is not None and parsed.limit is not None:
            groups = tuple(groups)[: parsed.limit]
        provenance = _source_provenance(
            snapshot_id=snapshot_id,
            dataset=dataset,
            includes_reconciliation=(result.history_scope == "seed_plus_confirmed_reconciliation"),
        )
        bind_authenticated_read_context(
            connection,
            authenticated_session_id=session_id,
            expected_snapshot_id=snapshot_id,
        )
        return {
            "operation": "metric",
            "snapshot_id": result.snapshot_id,
            "metric": result.metric,
            "value": result.value,
            "unit": result.unit,
            "metric_version": result.metric_version,
            "source": result.source,
            "period": result.period,
            "period_start": result.period_start,
            "period_end": result.period_end,
            "filters": dict(result.filters),
            "basis": result.basis,
            "seed_version": result.seed_version,
            "history_scope": result.history_scope,
            "group_by": result.group_by,
            "groups": _json_ready(groups),
            "provenance": provenance,
        }

    if parsed.operation == "top_counterparties":
        ranked = rank_counterparties(
            connection,
            session_id,
            period_start,
            period_end,
            direction=parsed.direction or "expense",
            category=parsed.category,
            limit=parsed.limit or _COUNTERPARTY_DEFAULT_LIMIT,
        )
        provenance = _source_provenance(
            snapshot_id=snapshot_id, dataset=dataset, includes_reconciliation=False
        )
        provenance["counterparty_scope"] = (
            "seed ledger rows only; gross amounts of one direction without refunds or bill "
            "splits, and without own-account transfers; aliases are fictional"
        )
        bind_authenticated_read_context(
            connection,
            authenticated_session_id=session_id,
            expected_snapshot_id=snapshot_id,
        )
        return {
            "operation": "top_counterparties",
            "period": {"start_date": parsed.start_date, "end_date": parsed.end_date},
            "category": parsed.category,
            "limit": parsed.limit or _COUNTERPARTY_DEFAULT_LIMIT,
            **ranked,
            "source": provenance,
        }

    rows = _movement_rows(context, dataset.id)
    predicates = _base_filters(
        rows,
        start_date=period_start,
        end_date=period_end,
        category=parsed.category,
        direction=parsed.direction,
        transaction_type=parsed.transaction_type,
    )
    period = {"start_date": parsed.start_date, "end_date": parsed.end_date}

    if parsed.operation == "count":
        if parsed.group_by is None:
            count_row = connection.execute(
                select(
                    func.count().label("count"),
                    func.sum(case((rows.c._source_order == 1, 1), else_=0)).label(
                        "reconciliation_count"
                    ),
                )
                .select_from(rows)
                .where(*predicates)
            ).one()
            total_count = int(count_row._mapping["count"])
            reconciliation_count = int(count_row._mapping["reconciliation_count"] or 0)
            groups = None
        else:
            if parsed.group_by == "date":
                group_key = rows.c.date
            elif parsed.group_by == "category":
                group_key = rows.c.category
            else:
                group_key = func.substr(cast(rows.c.date, String), 1, 7)
            grouped_rows = connection.execute(
                select(
                    group_key.label("key"),
                    func.count().label("count"),
                    func.sum(case((rows.c._source_order == 1, 1), else_=0)).label(
                        "reconciliation_count"
                    ),
                )
                .select_from(rows)
                .where(*predicates)
                .group_by(group_key)
                .order_by(group_key)
            ).all()
            total_count = sum(int(item._mapping["count"]) for item in grouped_rows)
            reconciliation_count = sum(
                int(item._mapping["reconciliation_count"] or 0) for item in grouped_rows
            )
            groups = [
                {
                    "key": item.key.isoformat() if isinstance(item.key, date) else str(item.key),
                    "count": int(item._mapping["count"]),
                }
                for item in grouped_rows
            ]
        provenance = _source_provenance(
            snapshot_id=snapshot_id,
            dataset=dataset,
            includes_reconciliation=reconciliation_count > 0,
        )
        response: dict[str, object] = {
            "operation": "count",
            "count": total_count,
            "period": period,
            "source": provenance,
        }
        if parsed.group_by is not None:
            response["group_by"] = parsed.group_by
            response["groups"] = groups
        bind_authenticated_read_context(
            connection,
            authenticated_session_id=session_id,
            expected_snapshot_id=snapshot_id,
        )
        return response

    limit = parsed.limit or 20
    order_clauses = [rows.c.date.desc()]
    if parsed.order_by == "amount_desc":
        order_clauses = [rows.c.amount_vnd.desc(), rows.c.date.desc()]
    order_clauses += [
        rows.c.category,
        rows.c.type,
        rows.c.direction,
        rows.c.amount_vnd,
        rows.c._source_order,
        rows.c._stable_id,
    ]
    transaction_rows = connection.execute(
        select(
            rows.c.date,
            rows.c.category,
            rows.c.type,
            rows.c.direction,
            rows.c.amount_vnd,
            func.count().over().label("_total_count"),
            func.sum(case((rows.c._source_order == 1, 1), else_=0))
            .over()
            .label("_reconciliation_count"),
        )
        .where(*predicates)
        .order_by(*order_clauses)
        .limit(limit)
    ).all()
    total_count = int(transaction_rows[0]._mapping["_total_count"]) if transaction_rows else 0
    reconciliation_count = (
        int(transaction_rows[0]._mapping["_reconciliation_count"] or 0) if transaction_rows else 0
    )
    provenance = _source_provenance(
        snapshot_id=snapshot_id,
        dataset=dataset,
        includes_reconciliation=reconciliation_count > 0,
    )
    transactions = [
        {
            "date": item.date.isoformat(),
            "category": item.category,
            "type": item.type,
            "direction": item.direction,
            "amount_vnd": int(item.amount_vnd),
        }
        for item in transaction_rows
    ]
    bind_authenticated_read_context(
        connection,
        authenticated_session_id=session_id,
        expected_snapshot_id=snapshot_id,
    )
    return {
        "operation": "list",
        "transactions": transactions,
        "count": total_count,
        "returned": len(transactions),
        "limit": limit,
        "has_more": total_count > len(transactions),
        "order_by": parsed.order_by or "date_desc",
        "period": period,
        "source": provenance,
    }


__all__ = [
    "InvalidReadToolArguments",
    "LedgerDatasetNotFound",
    "LedgerPeriodNotCovered",
    "ReadContextError",
    "SemanticQuery",
    "StaleReadSnapshot",
    "execute_semantic_query",
]
