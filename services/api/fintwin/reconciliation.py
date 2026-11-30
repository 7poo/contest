"""Session-scoped storage and idempotent commit for daily reconciliation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.engine import Connection

from .db_schema import (
    demo_datasets,
    ledger_reconciliation_drafts,
    ledger_reconciliation_entries,
    ledger_reconciliation_idempotency,
    sessions,
)
from .repository import lock_session_state, write_audit_event


class ReconciliationConfirmationError(Exception):
    """Base class for a rejected reconciliation confirmation."""


class ReconciliationNotFound(ReconciliationConfirmationError):
    """The draft is not owned by the authenticated session."""


class ReconciliationNotPending(ReconciliationConfirmationError):
    """The draft has already been confirmed or has expired."""


class ReconciliationStale(ReconciliationConfirmationError):
    """The draft was created against an older snapshot/version."""


class ReconciliationIdempotencyConflict(ReconciliationConfirmationError):
    """The request key is already assigned to a different draft."""


class ReconciliationEntryConflict(ReconciliationConfirmationError):
    """A stable UI entry ID was already committed for this dataset."""


@dataclass(frozen=True)
class ReconciliationReceipt:
    draft_id: str
    status: str
    version: int
    transaction_ids: list[str]
    transaction_count: int
    committed_at: str

    @classmethod
    def from_json(cls, value: dict) -> ReconciliationReceipt:
        return cls(**value)


def confirm_ledger_reconciliation(
    connection: Connection,
    *,
    session_id: str,
    draft_id: str,
    idempotency_key: str,
    request_id: str,
) -> ReconciliationReceipt:
    """Append staged entries and version bump in one replay-safe transaction.

    The owner row is always locked first. This shares the lock order used by
    plan/profile/bill confirmation, serializes session mutations on
    PostgreSQL, and makes a waiting stale confirmation observe the committed
    version before it writes.
    """
    if not idempotency_key or len(idempotency_key) > 128:
        raise ValueError("idempotency key must contain 1 to 128 characters")

    owner = lock_session_state(connection, session_id=session_id)
    if owner is None:
        raise ReconciliationNotFound("reconciliation draft not found for this session")

    prior = connection.execute(
        select(ledger_reconciliation_idempotency).where(
            ledger_reconciliation_idempotency.c.session_id == session_id,
            ledger_reconciliation_idempotency.c.request_key == idempotency_key,
        )
    ).first()
    if prior is not None:
        if prior.reconciliation_draft_id != draft_id:
            raise ReconciliationIdempotencyConflict(
                "idempotency key is already assigned to a different reconciliation draft"
            )
        return ReconciliationReceipt.from_json(prior.receipt_json)

    draft = connection.execute(
        select(ledger_reconciliation_drafts)
        .where(
            ledger_reconciliation_drafts.c.session_id == session_id,
            ledger_reconciliation_drafts.c.id == draft_id,
        )
        .with_for_update()
    ).first()
    if draft is None:
        raise ReconciliationNotFound("reconciliation draft not found for this session")
    if draft.status != "pending":
        raise ReconciliationNotPending("reconciliation draft is no longer pending")
    expires_at = draft.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at <= datetime.now(UTC):
        raise ReconciliationNotPending("reconciliation draft has expired")
    if (
        owner.current_snapshot_id != draft.base_snapshot_id
        or owner.version != draft.base_version
    ):
        raise ReconciliationStale("base snapshot/version is stale; create a new draft")

    dataset = connection.execute(
        select(demo_datasets.c.id).where(
            demo_datasets.c.session_id == session_id,
            demo_datasets.c.id == draft.dataset_id,
        )
    ).first()
    if dataset is None:
        raise ReconciliationNotFound("reconciliation dataset not found for this session")

    result = draft.result_json
    entries = result.get("entries") if isinstance(result, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ReconciliationNotFound("reconciliation draft is malformed")
    entry_ids = [entry.get("entry_id") for entry in entries if isinstance(entry, dict)]
    if len(entry_ids) != len(entries) or len(set(entry_ids)) != len(entry_ids):
        raise ReconciliationNotFound("reconciliation draft contains invalid entry IDs")

    existing_ids = connection.execute(
        select(ledger_reconciliation_entries.c.entry_id).where(
            ledger_reconciliation_entries.c.session_id == session_id,
            ledger_reconciliation_entries.c.dataset_id == draft.dataset_id,
            ledger_reconciliation_entries.c.entry_id.in_(entry_ids),
        )
    ).scalars().all()
    if existing_ids:
        raise ReconciliationEntryConflict("one or more entry IDs were already committed")

    transaction_ids: list[str] = []
    for entry in entries:
        transaction_id = str(uuid4())
        transaction_ids.append(transaction_id)
        connection.execute(
            ledger_reconciliation_entries.insert().values(
                id=transaction_id,
                session_id=session_id,
                dataset_id=draft.dataset_id,
                reconciliation_draft_id=draft.id,
                entry_id=entry["entry_id"],
                transaction_date=draft.transaction_date,
                direction=entry["direction"],
                amount_vnd=entry["amount_vnd"],
                category=entry["category"],
            )
        )

    new_version = owner.version + 1
    updated = connection.execute(
        update(sessions)
        .where(
            sessions.c.id == session_id,
            sessions.c.version == owner.version,
            sessions.c.current_snapshot_id == owner.current_snapshot_id,
        )
        .values(version=new_version)
    )
    if updated.rowcount != 1:
        raise ReconciliationStale("session changed during reconciliation; create a new draft")

    committed_at = datetime.now(UTC).isoformat()
    receipt = ReconciliationReceipt(
        draft_id=draft.id,
        status="committed",
        version=new_version,
        transaction_ids=transaction_ids,
        transaction_count=len(transaction_ids),
        committed_at=committed_at,
    )
    receipt_json = {
        "draft_id": receipt.draft_id,
        "status": receipt.status,
        "version": receipt.version,
        "transaction_ids": receipt.transaction_ids,
        "transaction_count": receipt.transaction_count,
        "committed_at": receipt.committed_at,
    }
    changed = connection.execute(
        update(ledger_reconciliation_drafts)
        .where(
            ledger_reconciliation_drafts.c.session_id == session_id,
            ledger_reconciliation_drafts.c.id == draft.id,
            ledger_reconciliation_drafts.c.status == "pending",
        )
        .values(status="committed")
    )
    if changed.rowcount != 1:
        raise ReconciliationNotPending("reconciliation draft is no longer pending")
    connection.execute(
        ledger_reconciliation_idempotency.insert().values(
            session_id=session_id,
            request_key=idempotency_key,
            reconciliation_draft_id=draft.id,
            receipt_json=receipt_json,
        )
    )
    write_audit_event(
        connection,
        session_id=session_id,
        event_type="ledger_reconciliation.confirmed",
        request_id=request_id,
        object_id=draft.id,
        metadata={"draft_id": draft.id, "reason": "structured_entries"},
    )
    return receipt
