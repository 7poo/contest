"""PostgreSQL ownership and idempotency checks; run after Alembic upgrade."""

import os
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fintwin.db_schema import (
    drafts,
    financial_snapshots,
    idempotency,
    scenarios,
    sessions,
)
from sqlalchemy import create_engine, insert, select, update
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.skipif(
    not os.environ.get("FINTWIN_POSTGRES_URL"), reason="PostgreSQL test URL not configured"
)


def test_postgres_rejects_cross_session_snapshot_and_duplicate_receipt():
    engine = create_engine(os.environ["FINTWIN_POSTGRES_URL"])
    first, second = str(uuid4()), str(uuid4())
    first_snapshot, second_snapshot = str(uuid4()), str(uuid4())
    now = datetime.now(UTC)
    with engine.begin() as connection:
        for session_id in (first, second):
            connection.execute(
                insert(sessions).values(
                    id=session_id,
                    token_hash=uuid4().hex + uuid4().hex,
                    expires_at=now + timedelta(hours=1),
                )
            )
        for session_id, snapshot_id in ((first, first_snapshot), (second, second_snapshot)):
            connection.execute(
                insert(financial_snapshots).values(
                    id=snapshot_id,
                    session_id=session_id,
                    version=1,
                    as_of_date=date(2026, 11, 28),
                    balance_vnd=35_000_000,
                    reserve_vnd=15_000_000,
                )
            )

    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            insert(scenarios).values(
                id=str(uuid4()),
                session_id=first,
                snapshot_id=second_snapshot,
                kind="purchase",
                assumptions_json={},
                result_json={},
            )
        )

    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            update(sessions)
            .where(sessions.c.id == first)
            .values(current_snapshot_id=second_snapshot)
        )

    draft_id = str(uuid4())
    with engine.begin() as connection:
        connection.execute(
            insert(drafts).values(
                id=draft_id,
                session_id=first,
                base_snapshot_id=first_snapshot,
                base_version=1,
                kind="plan",
                result_json={},
                expires_at=now + timedelta(minutes=15),
            )
        )
        connection.execute(
            insert(idempotency).values(
                session_id=first,
                request_key="request-1",
                draft_id=draft_id,
                receipt_json={"status": "committed"},
            )
        )

    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            insert(idempotency).values(
                session_id=first,
                request_key="request-1",
                draft_id=draft_id,
                receipt_json={"status": "committed"},
            )
        )

    with engine.connect() as connection:
        rows = connection.execute(
            select(idempotency.c.receipt_json).where(
                idempotency.c.session_id == first, idempotency.c.request_key == "request-1"
            )
        ).all()
    assert rows == [({"status": "committed"},)]
    engine.dispose()
