"""Shared helpers for tool handlers: profile loading, ledger windows, labels and dates.

Everything here is read-only. Handlers open their own connection through
``ToolContext.connection_factory``; nothing here writes or logs user data.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection

from ...db_schema import cashflow_items, demo_datasets, financial_snapshots, goals, sessions
from ...finance import CashItem, Snapshot
from ...semantic.registry import SemanticLayerError, query_metric
from ..insights import CATEGORY_LABELS, METRIC_LABELS, month_bounds, shift_month
from .base import ToolContext

MAX_HORIZON_DAYS = 365 * 3
INCOME_CATEGORIES = frozenset({"salary", "freelance", "allowance"})
PAYMENT_LABELS = {"cash": "trả thẳng", "installment": "trả góp", "defer": "hoãn mua"}


def parse_iso_date(value: str) -> date:
    """Canonical ``YYYY-MM-DD`` only; anything else is a ValueError."""
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("dates must use canonical YYYY-MM-DD format")
    return parsed


def canonical_date(value: str | None) -> str | None:
    if value is not None:
        parse_iso_date(value)
    return value


def vn_date(day: date) -> str:
    return f"{day.day:02d}/{day.month:02d}/{day.year}"


def month_text(key: str) -> str:
    """``"2026-10"`` -> ``"tháng 10/2026"``."""
    year, month = key.split("-")
    return f"tháng {month}/{year}"


def window_text(keys: list[str] | tuple[str, ...]) -> str:
    """Short period text for a run of months: one month, or first to last."""
    if len(keys) == 1:
        return month_text(keys[0])
    first, last = keys[0], keys[-1]
    return f"{len(keys)} tháng từ {first[5:]}/{first[:4]} đến {last[5:]}/{last[:4]}"


def category_text(code: str) -> str:
    return CATEGORY_LABELS.get(code, code)


def metric_text(metric: str) -> str:
    return METRIC_LABELS.get(metric, metric)  # type: ignore[call-overload]


def current_snapshot_id(connection: Connection, session_id: str) -> str | None:
    return connection.execute(
        select(sessions.c.current_snapshot_id).where(sessions.c.id == session_id)
    ).scalar_one_or_none()


def snapshot_is_current(context: ToolContext) -> bool:
    with context.connection_factory() as connection:
        return current_snapshot_id(connection, context.session_id) == context.snapshot_id


def load_profile(connection: Connection, session_id: str) -> dict[str, Any]:
    """The session's current snapshot with its cash items and goals (read only)."""
    session_row = connection.execute(
        select(sessions.c.version, sessions.c.current_snapshot_id).where(sessions.c.id == session_id)
    ).one()
    snapshot_row = connection.execute(
        select(financial_snapshots).where(financial_snapshots.c.id == session_row.current_snapshot_id)
    ).one()
    items = connection.execute(
        select(cashflow_items).where(cashflow_items.c.snapshot_id == snapshot_row.id)
    ).all()
    goal_rows = connection.execute(select(goals).where(goals.c.snapshot_id == snapshot_row.id)).all()
    return {
        "snapshot_id": snapshot_row.id,
        "version": session_row.version,
        "as_of": snapshot_row.as_of_date.isoformat(),
        "balance_vnd": snapshot_row.balance_vnd,
        "reserve_vnd": snapshot_row.reserve_vnd,
        "items": [
            {
                "kind": row.kind,
                "amount_vnd": row.amount_vnd,
                "due_date": row.due_date.isoformat(),
                "recurrence": row.recurrence,
                "essential": row.essential,
                "label": row.label,
            }
            for row in items
        ],
        "goals": [
            {
                "id": row.id,
                "name": row.name,
                "target_vnd": row.target_vnd,
                "funded_vnd": row.funded_vnd,
                "deadline": row.deadline.isoformat(),
                "priority": row.priority,
                "hard_deadline": row.hard_deadline,
            }
            for row in goal_rows
        ],
    }


def finance_snapshot(profile: dict[str, Any]) -> Snapshot:
    items = tuple(
        CashItem(
            date.fromisoformat(item["due_date"]),
            item["amount_vnd"] if item["kind"] == "income" else -item["amount_vnd"],
            item["label"],
            item.get("recurrence", "none"),
        )
        for item in profile["items"]
    )
    return Snapshot(
        profile["snapshot_id"],
        date.fromisoformat(profile["as_of"]),
        profile["balance_vnd"],
        profile["reserve_vnd"],
        items,
    )


def within_horizon(snapshot: Snapshot, *days: date) -> bool:
    return all(day <= snapshot.as_of + timedelta(days=MAX_HORIZON_DAYS) for day in days)


def complete_month_window(
    connection: Connection, session_id: str, months: int
) -> tuple[date, date] | None:
    """Inclusive date range of the last ``months`` whole months of the session's ledger history.

    A month the history only partly covers is left out, so averages never mix in a short month.
    """
    history_end = connection.execute(
        select(demo_datasets.c.history_end).where(demo_datasets.c.session_id == session_id)
    ).scalar_one_or_none()
    if history_end is None:
        return None
    last_start = history_end.replace(day=1)
    if history_end != month_bounds(history_end.year, history_end.month)[1]:
        last_start = shift_month(last_start, -1)
    first_start = shift_month(last_start, -(months - 1))
    return first_start, month_bounds(last_start.year, last_start.month)[1]


def ledger_groups(
    connection: Connection,
    session_id: str,
    metric: str,
    window: tuple[date, date],
    group_by: str,
    *,
    category: str | None = None,
) -> dict[str, int]:
    """``{group key: value}`` of one ledger metric over ``window`` (empty if the ledger lacks it)."""
    try:
        result = query_metric(
            connection,
            session_id,
            metric,
            {"category": category} if category else {},
            f"{window[0].isoformat()}:{window[1].isoformat()}",
            source="ledger",
            metric_version="v1",
            group_by=group_by,  # type: ignore[arg-type]
        )
    except SemanticLayerError:
        return {}
    return {group.key: int(group.value) for group in result.groups or ()}


def monthly_series(
    connection: Connection, session_id: str, months: int
) -> tuple[list[tuple[str, int, int]], tuple[date, date] | None]:
    """``(month, income, expense)`` of the last whole ledger months, oldest first, plus the window."""
    window = complete_month_window(connection, session_id, months)
    if window is None:
        return [], None
    income = ledger_groups(connection, session_id, "total_income", window, "month")
    expense = ledger_groups(connection, session_id, "actual_expense", window, "month")
    keys = sorted(income.keys() & expense.keys())
    return [(key, income[key], expense[key]) for key in keys], window


METRIC_ROLES = {
    "total_income": "income",
    "actual_expense": "expense",
    "cash_outflow": "expense",
    "net_cashflow": "net_cashflow",
    "savings_rate": "saving_share",
}


def metric_role(metric: str) -> str:
    """Fact role a semantic metric code carries (``other`` for an unknown code)."""
    return METRIC_ROLES.get(metric, "other")


def period_code(start: date, end: date) -> str:
    """``YYYY-MM`` for one month, ``YYYY-MM..YYYY-MM`` across months, ISO date for a single day."""
    if start == end:
        return start.isoformat()
    first, last = start.isoformat()[:7], end.isoformat()[:7]
    return first if first == last else f"{first}..{last}"


def group_period(group_by: str, key: str, fallback: str) -> str:
    """Period code of one group row: its own month/date when grouped by time, else the query's."""
    return key if group_by in ("month", "date") else fallback
