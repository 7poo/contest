"""Validated sidecar relations for expanded synthetic ledger events.

The source ledger keeps one row per cash movement. This module links those
rows into paired transfers, refunds, and receivable collections without
turning the ledger into a double-entry posting system. Callers provide the
authenticated session and dataset scope; every helper rechecks both against
the referenced rows before writing.
"""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.engine import Connection

from .db_schema import (
    ledger_accounts,
    ledger_bill_splits,
    ledger_extended_transaction_semantics,
    ledger_receivable_collections,
    ledger_receivables,
    ledger_refund_links,
    ledger_transaction_accounts,
    ledger_transaction_semantics,
    ledger_transactions,
    ledger_transfer_pairs,
)


class LedgerLinkError(ValueError):
    """A ledger relation does not match its source transaction facts."""


def create_account(
    connection: Connection,
    *,
    session_id: str,
    dataset_id: str,
    account_key: str,
    opening_balance_vnd: int,
    account_id: str | None = None,
) -> str:
    """Create one scoped synthetic account with an integer opening balance."""
    if not account_key or account_key.strip() != account_key or len(account_key) > 32:
        raise LedgerLinkError("account_key must be a non-empty normalized code")
    if type(opening_balance_vnd) is not int or opening_balance_vnd < 0:
        raise LedgerLinkError("opening_balance_vnd must be a non-negative integer")
    resolved_id = account_id or str(uuid4())
    connection.execute(
        ledger_accounts.insert().values(
            id=resolved_id,
            session_id=session_id,
            dataset_id=dataset_id,
            account_key=account_key,
            opening_balance_vnd=opening_balance_vnd,
        )
    )
    return resolved_id


def assign_transaction_account(
    connection: Connection,
    *,
    session_id: str,
    dataset_id: str,
    transaction_id: str,
    account_id: str,
) -> None:
    """Assign a source movement to an account after checking both scopes."""
    transaction = _transaction(connection, session_id, dataset_id, transaction_id)
    account = connection.execute(
        select(ledger_accounts.c.id).where(
            ledger_accounts.c.id == account_id,
            ledger_accounts.c.session_id == session_id,
            ledger_accounts.c.dataset_id == dataset_id,
        )
    ).first()
    if account is None:
        raise LedgerLinkError("account not found for this session and dataset")
    connection.execute(
        ledger_transaction_accounts.insert().values(
            row_key=transaction.row_key,
            session_id=session_id,
            dataset_id=dataset_id,
            account_id=account_id,
        )
    )


def pair_internal_transfer(
    connection: Connection,
    *,
    session_id: str,
    dataset_id: str,
    transfer_code: str,
    outgoing_transaction_id: str,
    incoming_transaction_id: str,
    source_account_id: str,
    destination_account_id: str,
    link_id: str | None = None,
) -> str:
    """Link an equal-date/equal-amount expense and income transfer leg.

    The code is unique within a session. Both source movements must have the
    `internal_transfer` type and account assignments that match the explicit
    source and destination account IDs. This prevents linking rows from
    different sessions or datasets even though legacy transaction tables
    only have globally unique transaction IDs.
    """
    if not transfer_code or transfer_code.strip() != transfer_code or len(transfer_code) > 64:
        raise LedgerLinkError("transfer_code must be a non-empty normalized code")
    if outgoing_transaction_id == incoming_transaction_id:
        raise LedgerLinkError("transfer legs must use distinct transactions")
    if source_account_id == destination_account_id:
        raise LedgerLinkError("transfer legs must use different accounts")

    outgoing = _transaction(connection, session_id, dataset_id, outgoing_transaction_id)
    incoming = _transaction(connection, session_id, dataset_id, incoming_transaction_id)
    if _transaction_type(connection, outgoing_transaction_id) != "internal_transfer":
        raise LedgerLinkError("outgoing transfer leg must have internal_transfer type")
    if _transaction_type(connection, incoming_transaction_id) != "internal_transfer":
        raise LedgerLinkError("incoming transfer leg must have internal_transfer type")
    if outgoing.direction != "expense" or incoming.direction != "income":
        raise LedgerLinkError("transfer legs must have opposite expense/income directions")
    if outgoing.amount_vnd != incoming.amount_vnd:
        raise LedgerLinkError("transfer legs must have the same integer VND amount")
    if outgoing.transaction_date != incoming.transaction_date:
        raise LedgerLinkError("transfer legs must have the same transaction date")
    _require_assigned_account(
        connection,
        session_id=session_id,
        dataset_id=dataset_id,
        transaction_id=outgoing_transaction_id,
        account_id=source_account_id,
    )
    _require_assigned_account(
        connection,
        session_id=session_id,
        dataset_id=dataset_id,
        transaction_id=incoming_transaction_id,
        account_id=destination_account_id,
    )
    resolved_id = link_id or str(uuid4())
    connection.execute(
        ledger_transfer_pairs.insert().values(
            id=resolved_id,
            session_id=session_id,
            dataset_id=dataset_id,
            transfer_code=transfer_code,
            outgoing_row_key=outgoing.row_key,
            incoming_row_key=incoming.row_key,
            source_account_id=source_account_id,
            destination_account_id=destination_account_id,
        )
    )
    return resolved_id


def link_refund(
    connection: Connection,
    *,
    session_id: str,
    dataset_id: str,
    original_transaction_id: str,
    refund_transaction_id: str,
    link_id: str | None = None,
) -> str:
    """Link a refund inflow to an original expense, with cumulative limits."""
    if original_transaction_id == refund_transaction_id:
        raise LedgerLinkError("refund must reference a separate original transaction")
    original = _transaction(
        connection, session_id, dataset_id, original_transaction_id, for_update=True
    )
    refund = _transaction(connection, session_id, dataset_id, refund_transaction_id)
    if _transaction_type(connection, original_transaction_id) != "expense":
        raise LedgerLinkError("refund origin must have expense transaction type")
    if _transaction_type(connection, refund_transaction_id) != "refund":
        raise LedgerLinkError("refund row must have refund transaction type")
    if original.direction != "expense" or refund.direction != "income":
        raise LedgerLinkError("refund must link an expense to an income movement")
    if refund.transaction_date < original.transaction_date:
        raise LedgerLinkError("refund date cannot precede its original expense")
    if refund.category != original.category:
        raise LedgerLinkError("refund category must match its original expense")
    if refund.amount_vnd > original.amount_vnd:
        raise LedgerLinkError("refund cannot exceed its original expense")
    linked = connection.execute(
        select(func.coalesce(func.sum(ledger_refund_links.c.amount_vnd), 0)).where(
            ledger_refund_links.c.session_id == session_id,
            ledger_refund_links.c.dataset_id == dataset_id,
            ledger_refund_links.c.original_row_key == original.row_key,
        )
    ).scalar_one()
    if linked + refund.amount_vnd > original.amount_vnd:
        raise LedgerLinkError("cumulative refunds cannot exceed the original expense")
    resolved_id = link_id or str(uuid4())
    connection.execute(
        ledger_refund_links.insert().values(
            id=resolved_id,
            session_id=session_id,
            dataset_id=dataset_id,
            original_row_key=original.row_key,
            refund_row_key=refund.row_key,
            amount_vnd=refund.amount_vnd,
        )
    )
    return resolved_id


def create_receivable(
    connection: Connection,
    *,
    session_id: str,
    dataset_id: str,
    paid_on_behalf_transaction_id: str,
    receivable_id: str | None = None,
) -> str:
    """Open one receivable for a verified `paid_on_behalf` expense."""
    paid = _transaction(connection, session_id, dataset_id, paid_on_behalf_transaction_id)
    if _transaction_type(connection, paid_on_behalf_transaction_id) != "paid_on_behalf":
        raise LedgerLinkError("receivable origin must have paid_on_behalf type")
    if paid.direction != "expense":
        raise LedgerLinkError("paid_on_behalf movement must have expense direction")
    resolved_id = receivable_id or str(uuid4())
    connection.execute(
        ledger_receivables.insert().values(
            id=resolved_id,
            session_id=session_id,
            dataset_id=dataset_id,
            paid_on_behalf_row_key=paid.row_key,
            amount_vnd=paid.amount_vnd,
        )
    )
    return resolved_id


def create_bill_receivable(
    connection: Connection,
    *,
    session_id: str,
    dataset_id: str,
    source_transaction_id: str,
    bill_draft_id: str,
    total_vnd: int,
    payer_share_vnd: int,
    allocations: dict,
    receivable_id: str | None = None,
) -> str:
    """Attach a structured bill allocation to an existing expense movement.

    Unlike `create_receivable()`, this path keeps an ordinary `expense`
    transaction's semantic row intact. The sidecar records the other
    participants' amount as a receivable and the payer's share for consumption
    metrics. It never inserts or edits a cash movement.
    """
    source = _transaction(connection, session_id, dataset_id, source_transaction_id)
    if _transaction_type(connection, source_transaction_id) != "expense":
        raise LedgerLinkError("bill source must have ordinary expense transaction type")
    if source.direction != "expense":
        raise LedgerLinkError("bill source must have expense direction")
    if type(total_vnd) is not int or total_vnd <= 0 or type(payer_share_vnd) is not int:
        raise LedgerLinkError("bill amounts must be positive integer VND values")
    if source.amount_vnd != total_vnd:
        raise LedgerLinkError("bill total must equal the source expense amount")
    if not 0 <= payer_share_vnd < total_vnd:
        raise LedgerLinkError("payer share must be non-negative and less than the bill total")
    if not isinstance(allocations, dict):
        raise LedgerLinkError("bill allocations must be a structured object")

    existing_receivable = connection.execute(
        select(ledger_receivables.c.id).where(
            ledger_receivables.c.session_id == session_id,
            ledger_receivables.c.dataset_id == dataset_id,
            ledger_receivables.c.paid_on_behalf_row_key == source.row_key,
        )
    ).first()
    if existing_receivable is not None:
        raise LedgerLinkError("source expense already has a receivable")

    resolved_id = receivable_id or str(uuid4())
    connection.execute(
        ledger_receivables.insert().values(
            id=resolved_id,
            session_id=session_id,
            dataset_id=dataset_id,
            paid_on_behalf_row_key=source.row_key,
            amount_vnd=total_vnd - payer_share_vnd,
        )
    )
    connection.execute(
        ledger_bill_splits.insert().values(
            bill_draft_id=bill_draft_id,
            session_id=session_id,
            dataset_id=dataset_id,
            source_row_key=source.row_key,
            receivable_id=resolved_id,
            total_vnd=total_vnd,
            payer_share_vnd=payer_share_vnd,
            receivable_vnd=total_vnd - payer_share_vnd,
            allocations_json=allocations,
        )
    )
    return resolved_id


def record_receivable_collection(
    connection: Connection,
    *,
    session_id: str,
    dataset_id: str,
    receivable_id: str,
    transaction_id: str,
    link_id: str | None = None,
) -> str:
    """Apply one income movement to a same-scope receivable.

    Collections may be partial, but every collection row must exactly match
    its source transaction amount. The sum of links can never exceed the
    original paid-on-behalf amount.
    """
    receivable = connection.execute(
        select(ledger_receivables).where(
            ledger_receivables.c.id == receivable_id,
            ledger_receivables.c.session_id == session_id,
            ledger_receivables.c.dataset_id == dataset_id,
        ).with_for_update()
    ).first()
    if receivable is None:
        raise LedgerLinkError("receivable not found for this session and dataset")
    paid = connection.execute(
        select(ledger_transactions).where(
            ledger_transactions.c.dataset_id == dataset_id,
            ledger_transactions.c.row_key == receivable.paid_on_behalf_row_key,
            ledger_transactions.c.session_id == session_id,
        )
    ).one()
    collected = _transaction(connection, session_id, dataset_id, transaction_id)
    if _transaction_type(connection, transaction_id) != "receivable":
        raise LedgerLinkError("collection transaction must have receivable type")
    if collected.direction != "income":
        raise LedgerLinkError("receivable collection must have income direction")
    if collected.transaction_date < paid.transaction_date:
        raise LedgerLinkError("collection date cannot precede the paid_on_behalf movement")
    prior = connection.execute(
        select(func.coalesce(func.sum(ledger_receivable_collections.c.amount_vnd), 0)).where(
            ledger_receivable_collections.c.session_id == session_id,
            ledger_receivable_collections.c.dataset_id == dataset_id,
            ledger_receivable_collections.c.receivable_id == receivable_id,
        )
    ).scalar_one()
    if prior + collected.amount_vnd > receivable.amount_vnd:
        raise LedgerLinkError("collections cannot exceed the original receivable amount")
    resolved_id = link_id or str(uuid4())
    connection.execute(
        ledger_receivable_collections.insert().values(
            id=resolved_id,
            session_id=session_id,
            dataset_id=dataset_id,
            receivable_id=receivable_id,
            row_key=collected.row_key,
            amount_vnd=collected.amount_vnd,
        )
    )
    return resolved_id


def _transaction(
    connection: Connection,
    session_id: str,
    dataset_id: str,
    transaction_id: str,
    *,
    for_update: bool = False,
):
    query = select(ledger_transactions).where(
        ledger_transactions.c.id == transaction_id,
        ledger_transactions.c.session_id == session_id,
        ledger_transactions.c.dataset_id == dataset_id,
    )
    if for_update:
        query = query.with_for_update()
    row = connection.execute(query).first()
    if row is None:
        raise LedgerLinkError("transaction not found for this session and dataset")
    return row


def _transaction_type(connection: Connection, transaction_id: str) -> str:
    transaction_type = connection.execute(
        select(ledger_extended_transaction_semantics.c.transaction_type).where(
            ledger_extended_transaction_semantics.c.transaction_id == transaction_id
        )
    ).scalar_one_or_none()
    if transaction_type is None:
        transaction_type = connection.execute(
            select(ledger_transaction_semantics.c.transaction_type).where(
                ledger_transaction_semantics.c.transaction_id == transaction_id
            )
        ).scalar_one_or_none()
    if transaction_type is None:
        raise LedgerLinkError("transaction has no canonical semantic type")
    return transaction_type


def _require_assigned_account(
    connection: Connection,
    *,
    session_id: str,
    dataset_id: str,
    transaction_id: str,
    account_id: str,
) -> None:
    found = connection.execute(
        select(ledger_transaction_accounts.c.account_id).where(
            ledger_transaction_accounts.c.row_key
            == select(ledger_transactions.c.row_key)
            .where(
                ledger_transactions.c.id == transaction_id,
                ledger_transactions.c.session_id == session_id,
                ledger_transactions.c.dataset_id == dataset_id,
            )
            .scalar_subquery(),
            ledger_transaction_accounts.c.dataset_id == dataset_id,
            ledger_transaction_accounts.c.session_id == session_id,
        )
    ).scalar_one_or_none()
    if found != account_id:
        raise LedgerLinkError("transaction account does not match the transfer leg")
