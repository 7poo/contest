"""Ranking of pseudonymous counterparties over the seed ledger.

A counterparty is a fictional alias attached to a ledger row through a sidecar
table, so ``ledger_transactions`` keeps its grain. Amounts here are gross
movement amounts of one direction: refunds, bill-split receivables and
confirmed reconciliation overlay rows are not applied or included. Transfers
between the user's own accounts are never linked to a counterparty and are
left out of the total so shares are not diluted by money that never left.
No identifier (session, dataset, row, counterparty) is returned.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.engine import Connection

from ..db_schema import (
    canonical_transaction_type_expression,
    ledger_counterparties,
    ledger_extended_transaction_semantics,
    ledger_transaction_counterparties,
    ledger_transaction_semantics,
    ledger_transactions,
)

DEFAULT_LIMIT = 5
MAX_LIMIT = 20


def _scoped_rows(session_id: str, start: date, end: date, direction: str, category: str | None):
    """Seed rows of one direction in the period, without own-account transfer legs."""
    kind = canonical_transaction_type_expression()
    predicates = [
        ledger_transactions.c.session_id == session_id,
        ledger_transactions.c.direction == direction,
        ledger_transactions.c.transaction_date >= start,
        ledger_transactions.c.transaction_date <= end,
        func.coalesce(kind, "") != "internal_transfer",
    ]
    if category is not None:
        predicates.append(ledger_transactions.c.category == category)
    source = ledger_transactions.outerjoin(
        ledger_transaction_semantics,
        ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
    ).outerjoin(
        ledger_extended_transaction_semantics,
        ledger_extended_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
    )
    return source, predicates


def rank_counterparties(
    connection: Connection,
    session_id: str,
    start: date,
    end: date,
    *,
    direction: str = "expense",
    category: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Largest counterparties by gross amount, plus how much of the total is unattributed."""
    if direction not in ("expense", "income"):
        raise ValueError("direction must be expense or income")
    limit = max(1, min(int(limit), MAX_LIMIT))
    source, predicates = _scoped_rows(session_id, start, end, direction, category)
    total = int(
        connection.execute(
            select(func.coalesce(func.sum(ledger_transactions.c.amount_vnd), 0))
            .select_from(source)
            .where(*predicates)
        ).scalar_one()
    )
    amount = func.sum(ledger_transactions.c.amount_vnd).label("amount_vnd")
    linked = source.join(
        ledger_transaction_counterparties,
        ledger_transaction_counterparties.c.transaction_id == ledger_transactions.c.id,
    ).join(
        ledger_counterparties,
        ledger_counterparties.c.id == ledger_transaction_counterparties.c.counterparty_id,
    )
    grouped = (
        select(
            ledger_counterparties.c.alias,
            ledger_counterparties.c.kind,
            amount,
            func.count().label("transactions"),
        )
        .select_from(linked)
        .where(*predicates, ledger_counterparties.c.dataset_id == ledger_transactions.c.dataset_id)
        .group_by(ledger_counterparties.c.alias, ledger_counterparties.c.kind)
    )
    linked_total = int(
        connection.execute(
            select(func.coalesce(func.sum(grouped.subquery().c.amount_vnd), 0))
        ).scalar_one()
    )
    rows = connection.execute(
        grouped.order_by(amount.desc(), ledger_counterparties.c.alias).limit(limit)
    ).all()
    return {
        "direction": direction,
        "total_vnd": total,
        "attributed_vnd": linked_total,
        "unattributed_vnd": total - linked_total,
        "groups": [
            {
                "alias": row.alias,
                "kind": row.kind,
                "amount_vnd": int(row.amount_vnd),
                "transactions": int(row.transactions),
                "share_bp": int(row.amount_vnd) * 10_000 // total if total else 0,
            }
            for row in rows
        ],
    }
