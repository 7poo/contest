"""Read-only, session-scoped logical mart over the operational ledger.

These SQLAlchemy CTEs describe a star-shaped view for analytics without
creating a physical schema, copying rows, or changing the ledger API.
Callers must supply a trusted backend session ID; it is bound into every
source selectable below.
"""

from dataclasses import dataclass

from sqlalchemy import case, extract, select
from sqlalchemy.sql.selectable import CTE

from ..db_schema import (
    canonical_transaction_type_expression,
    demo_datasets,
    ledger_extended_transaction_semantics,
    ledger_transaction_semantics,
    ledger_transactions,
)


@dataclass(frozen=True)
class TransactionMart:
    """Named logical dimensions and one-row-per-source-transaction fact."""

    fact_transaction: CTE
    dim_date: CTE
    dim_category: CTE
    dim_profile: CTE


def build_transaction_mart(session_id: str) -> TransactionMart:
    """Build session-scoped logical mart selectables for a trusted caller.

    `fact_transaction` keeps the operational transaction ID as its grain and
    carries natural dimension keys (`date_key`, `category_key`, `dataset_key`).
    `dim_profile` describes a dataset's synthetic profile archetype; it does
    not represent a real user. Legacy rows without a sidecar classification
    use the canonical direction/category fallback from `db_schema.py`.
    """
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("session_id must be a non-empty trusted backend value")

    semantics_join = (
        ledger_transactions.outerjoin(
            ledger_transaction_semantics,
            ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
        ).outerjoin(
            ledger_extended_transaction_semantics,
            ledger_extended_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
        )
    )
    fact_transaction = (
        select(
            ledger_transactions.c.id.label("source_transaction_id"),
            ledger_transactions.c.session_id,
            ledger_transactions.c.dataset_id.label("dataset_key"),
            ledger_transactions.c.transaction_date.label("date_key"),
            ledger_transactions.c.category.label("category_key"),
            ledger_transactions.c.direction,
            canonical_transaction_type_expression().label("transaction_type"),
            ledger_transactions.c.amount_vnd,
            case(
                (ledger_transactions.c.direction == "income", ledger_transactions.c.amount_vnd),
                (ledger_transactions.c.direction == "expense", -ledger_transactions.c.amount_vnd),
                else_=None,
            ).label("cash_movement_vnd"),
        )
        .select_from(semantics_join)
        .where(ledger_transactions.c.session_id == session_id)
        .cte("fact_transaction")
    )

    dim_date = (
        select(
            fact_transaction.c.date_key,
            extract("year", fact_transaction.c.date_key).label("year"),
            extract("month", fact_transaction.c.date_key).label("month"),
            extract("day", fact_transaction.c.date_key).label("day"),
        )
        .distinct()
        .cte("dim_date")
    )
    dim_category = (
        select(fact_transaction.c.category_key)
        .distinct()
        .cte("dim_category")
    )
    dim_profile = (
        select(
            demo_datasets.c.id.label("dataset_key"),
            demo_datasets.c.session_id,
            demo_datasets.c.profile_key.label("profile_archetype"),
            demo_datasets.c.basis,
            demo_datasets.c.seed_version,
        )
        .where(demo_datasets.c.session_id == session_id)
        .cte("dim_profile")
    )

    return TransactionMart(
        fact_transaction=fact_transaction,
        dim_date=dim_date,
        dim_category=dim_category,
        dim_profile=dim_profile,
    )
