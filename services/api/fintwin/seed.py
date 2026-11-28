"""Synthetic demo seed for the PostgreSQL release store (B03.4).

No real user data. The numbers mirror the contest fixture already frozen in
`finance.demo_snapshot()` and `docs/api-contract.md` B01.3 (35,000,000 VND
balance, 15,000,000 VND reserve, 8,000,000 VND pre-salary obligation,
12,000,000 VND safe-to-spend to 2026-11-30) so the migration path can be
smoke-tested end to end: `alembic upgrade head` on an empty DB, then
`seed_demo_session()`, then read the session/snapshot back.

TTL / cleanup policy (not yet enforced by code — recorded here per B03.4
until B04/B09 wire an actual sweeper):
- Demo sessions created by this seed, and by `POST /demo/session` once that
  route moves to this store, are not meant to live forever. `sessions.status`
  already has an 'expired' value (see `ck_sessions_status`); the intended
  policy is `expires_at = created_at + 24h` for demo sessions, flipped to
  'expired' by a periodic job rather than deleted outright, so audit_events
  and committed plans remain inspectable.
- `drafts.expires_at` should be short (the API contract's pending window,
  on the order of 15-30 minutes) since a draft is only a priced-but-unconfirmed
  preview; an expired pending draft must 409 on confirm, not silently commit.
- Cleanup must never delete a row referenced by a committed `plans` row
  (plans are append-only per `docs/codemap.md`); a cleanup job should only
  mark expired/delete sessions and drafts that have no committed plan
  attached, and must never touch `idempotency` receipts for committed plans
  since those are the replay record.
- This module never seeds `idempotency` or `plans` rows: seeding only sets
  up a session + snapshot + cashflow items + goals, matching what
  `POST /demo/session` currently produces on SQLite. Plans are created by
  going through the real draft -> confirm path, even for demo data.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.engine import Connection

from .db_schema import cashflow_items, financial_snapshots, goals, sessions

SEED_VERSION = "demo-v1"
DEMO_SESSION_TTL = timedelta(hours=24)


@dataclass(frozen=True)
class DemoSeedResult:
    session_id: str
    token: str
    snapshot_id: str
    version: int


def seed_demo_session(
    connection: Connection,
    *,
    session_id: str,
    snapshot_id: str,
    now: datetime | None = None,
) -> DemoSeedResult:
    """Insert one synthetic demo session + snapshot (idempotent per id).

    Caller supplies `session_id`/`snapshot_id` (and owns the transaction)
    so this can be called repeatedly in tests/demos without colliding with
    real identifiers minted by `POST /demo/session`. Returns the one-time
    plaintext token (only the hash is stored, same rule as `app.py`).
    """
    existing = connection.execute(
        select(sessions.c.id).where(sessions.c.id == session_id)
    ).first()
    if existing is not None:
        row = connection.execute(
            select(sessions.c.version, sessions.c.current_snapshot_id).where(
                sessions.c.id == session_id
            )
        ).one()
        return DemoSeedResult(
            session_id=session_id,
            token="",
            snapshot_id=row.current_snapshot_id or snapshot_id,
            version=row.version,
        )

    moment = now or datetime.now(UTC)
    token = secrets.token_urlsafe(32)
    as_of = date(2026, 11, 28)

    connection.execute(
        sessions.insert().values(
            id=session_id,
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            version=1,
            status="active",
            created_at=moment,
            expires_at=moment + DEMO_SESSION_TTL,
        )
    )
    connection.execute(
        financial_snapshots.insert().values(
            id=snapshot_id,
            session_id=session_id,
            version=1,
            as_of_date=as_of,
            balance_vnd=35_000_000,
            reserve_vnd=15_000_000,
        )
    )
    connection.execute(
        cashflow_items.insert().values(
            id=str(uuid4()),
            snapshot_id=snapshot_id,
            kind="expense",
            amount_vnd=8_000_000,
            due_date=date(2026, 11, 29),
            recurrence="none",
            essential=True,
            label="pre-salary essentials",
        )
    )
    connection.execute(
        cashflow_items.insert().values(
            id=str(uuid4()),
            snapshot_id=snapshot_id,
            kind="income",
            amount_vnd=20_000_000,
            due_date=date(2026, 12, 1),
            recurrence="monthly",
            essential=False,
            label="salary",
        )
    )
    connection.execute(
        cashflow_items.insert().values(
            id=str(uuid4()),
            snapshot_id=snapshot_id,
            kind="expense",
            amount_vnd=12_000_000,
            due_date=date(2026, 12, 15),
            recurrence="monthly",
            essential=True,
            label="monthly essentials",
        )
    )
    connection.execute(
        goals.insert().values(
            id=str(uuid4()),
            snapshot_id=snapshot_id,
            name="demo emergency top-up",
            target_vnd=20_000_000,
            funded_vnd=0,
            deadline=date(2027, 11, 28),
            priority=3,
            hard_deadline=False,
        )
    )
    connection.execute(
        sessions.update()
        .where(sessions.c.id == session_id)
        .values(current_snapshot_id=snapshot_id)
    )
    return DemoSeedResult(
        session_id=session_id, token=token, snapshot_id=snapshot_id, version=1
    )
