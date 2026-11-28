"""PostgreSQL repository/transaction layer (B03.3).

This module is the single place that performs the write-path atomicity
invariant the SQLite `confirm_plan` in `app.py` already follows: insert plan
+ flip draft status + record the idempotency receipt + write an audit event
all happen inside exactly one DB transaction, or none of them happen.

Not wired into the live API yet: `app.py` still runs on SQLite until B04
switches the session/profile/plan routes over. This module is proven against
a real PostgreSQL test container (see `compose.pgtest.yaml`, used by
`tests/test_db.py`), per `docs/release-plan-be.md` B03.3's own instruction
not to treat SQLite as equivalent proof of locking/transaction behavior.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import Engine, create_engine, select
from sqlalchemy.engine import Connection

from .db_schema import audit_events, drafts, idempotency, plans, sessions


class PlanConfirmationError(Exception):
    """Base class for a rejected /plans/{draft_id}/confirm attempt.

    Each subclass maps to the HTTP status the API contract already assigns
    to that case (see docs/api-contract.md's error table); this module
    stays transport-agnostic and only raises typed exceptions.
    """


class DraftNotFound(PlanConfirmationError):
    """No pending draft with this id for this session (maps to 404)."""


class DraftNotPending(PlanConfirmationError):
    """Draft already committed or expired; replay must go through idempotency,
    not a second confirm (maps to 409)."""


class StaleSnapshot(PlanConfirmationError):
    """session.version moved since the draft was created; recreate draft
    (maps to 409)."""


class IdempotencyKeyConflict(PlanConfirmationError):
    """Same (session_id, request_key) was already used for a different
    draft_id; never silently overwritten (maps to 409)."""


@dataclass(frozen=True)
class PlanReceipt:
    plan_id: str
    draft_id: str
    status: str
    version: int


def get_engine(url: str | None = None) -> Engine:
    """Create an engine for the PostgreSQL release store.

    `url` defaults to `FINTWIN_POSTGRES_URL`, matching `db/migrations/env.py`.
    Raises KeyError/ValueError the same way `env.py` does when misconfigured,
    rather than silently falling back to SQLite.
    """
    resolved = url or os.environ["FINTWIN_POSTGRES_URL"]
    if not resolved.startswith("postgresql+psycopg://"):
        raise ValueError("FINTWIN_POSTGRES_URL must use postgresql+psycopg://")
    return create_engine(resolved)


def confirm_plan(
    connection: Connection,
    *,
    session_id: str,
    draft_id: str,
    idempotency_key: str,
    request_id: str,
) -> PlanReceipt:
    """Confirm a pending draft.

    Caller owns the transaction boundary (call inside `engine.begin()` or an
    already-open `Connection` in a transaction) so insert plan + flip draft
    status + idempotency receipt + audit event commit or roll back together.
    Raising from here must leave no partial row behind.
    """
    prior = connection.execute(
        select(idempotency.c.receipt_json).where(
            idempotency.c.session_id == session_id,
            idempotency.c.request_key == idempotency_key,
        )
    ).first()
    if prior is not None:
        receipt = prior[0]
        if receipt.get("draft_id") != draft_id:
            raise IdempotencyKeyConflict("idempotency key reused for another draft")
        return PlanReceipt(
            plan_id=receipt["plan_id"],
            draft_id=receipt["draft_id"],
            status=receipt["status"],
            version=receipt["version"],
        )

    draft = connection.execute(
        select(
            drafts.c.id,
            drafts.c.base_version,
            drafts.c.status,
            drafts.c.result_json,
        ).where(drafts.c.id == draft_id, drafts.c.session_id == session_id)
    ).first()
    if draft is None:
        raise DraftNotFound("draft not found")
    if draft.status != "pending":
        raise DraftNotPending("draft already committed or expired")

    current_version = connection.execute(
        select(sessions.c.version).where(sessions.c.id == session_id)
    ).scalar_one()
    if current_version != draft.base_version:
        raise StaleSnapshot("snapshot changed; recreate draft")

    plan_id = str(uuid4())
    connection.execute(
        plans.insert().values(
            id=plan_id,
            session_id=session_id,
            draft_id=draft_id,
            result_json=draft.result_json,
            version=current_version,
        )
    )
    connection.execute(
        drafts.update().where(drafts.c.id == draft_id).values(status="committed")
    )
    receipt = {
        "plan_id": plan_id,
        "draft_id": draft_id,
        "status": "committed",
        "version": current_version,
    }
    connection.execute(
        idempotency.insert().values(
            session_id=session_id,
            request_key=idempotency_key,
            draft_id=draft_id,
            receipt_json=receipt,
        )
    )
    connection.execute(
        audit_events.insert().values(
            id=str(uuid4()),
            session_id=session_id,
            event_type="plan.confirmed",
            request_id=request_id,
            object_id=plan_id,
            metadata_json={"draft_id": draft_id},
        )
    )
    return PlanReceipt(plan_id=plan_id, draft_id=draft_id, status="committed", version=current_version)


def list_plans(connection: Connection, *, session_id: str) -> list[dict]:
    rows = connection.execute(
        select(
            plans.c.id,
            plans.c.draft_id,
            plans.c.result_json,
            plans.c.version,
            plans.c.created_at,
        )
        .where(plans.c.session_id == session_id)
        .order_by(plans.c.created_at, plans.c.id)
    ).all()
    return [
        {
            "id": row.id,
            "draft_id": row.draft_id,
            "result": row.result_json,
            "version": row.version,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]
