"""PostgreSQL repository/transaction tests (B03.3); run after Alembic upgrade.

Mirrors the atomicity invariant the SQLite `confirm_plan` in app.py already
follows (insert plan + flip draft status + idempotency receipt + audit event
in one transaction) but proves it against a real PostgreSQL test container,
per docs/release-plan-be.md's own instruction not to treat SQLite as
equivalent proof of locking/transaction behavior.
"""

import os
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fintwin.db_schema import (
    audit_events,
    drafts,
    financial_snapshots,
    idempotency,
    plans,
    sessions,
)
from fintwin.repository import (
    DraftNotFound,
    IdempotencyKeyConflict,
    StaleSnapshot,
    confirm_plan,
)
from fintwin.seed import seed_demo_session
from sqlalchemy import create_engine, func, select

pytestmark = pytest.mark.skipif(
    not os.environ.get("FINTWIN_POSTGRES_URL"), reason="PostgreSQL test URL not configured"
)


def _engine():
    return create_engine(os.environ["FINTWIN_POSTGRES_URL"])


def _make_session_with_draft(connection, *, base_version: int = 1, draft_status: str = "pending"):
    now = datetime.now(UTC)
    session_id, snapshot_id, draft_id = str(uuid4()), str(uuid4()), str(uuid4())
    connection.execute(
        sessions.insert().values(
            id=session_id,
            token_hash=uuid4().hex + uuid4().hex,
            version=base_version,
            expires_at=now + timedelta(hours=1),
        )
    )
    connection.execute(
        financial_snapshots.insert().values(
            id=snapshot_id,
            session_id=session_id,
            version=1,
            as_of_date=date(2026, 11, 28),
            balance_vnd=35_000_000,
            reserve_vnd=15_000_000,
        )
    )
    connection.execute(
        drafts.insert().values(
            id=draft_id,
            session_id=session_id,
            base_snapshot_id=snapshot_id,
            base_version=base_version,
            kind="plan",
            result_json={"available_vnd": 12_000_000},
            status=draft_status,
            expires_at=now + timedelta(minutes=15),
        )
    )
    return session_id, draft_id


def test_confirm_plan_writes_plan_draft_idempotency_and_audit_in_one_transaction():
    engine = _engine()
    with engine.begin() as connection:
        session_id, draft_id = _make_session_with_draft(connection)
        receipt = confirm_plan(
            connection,
            session_id=session_id,
            draft_id=draft_id,
            idempotency_key="req-1",
            request_id=str(uuid4()),
        )

    with engine.connect() as connection:
        plan_rows = connection.execute(
            select(func.count()).select_from(plans).where(plans.c.draft_id == draft_id)
        ).scalar_one()
        draft_status = connection.execute(
            select(drafts.c.status).where(drafts.c.id == draft_id)
        ).scalar_one()
        idempotency_rows = connection.execute(
            select(func.count())
            .select_from(idempotency)
            .where(idempotency.c.session_id == session_id, idempotency.c.request_key == "req-1")
        ).scalar_one()
        audit_rows = connection.execute(
            select(func.count())
            .select_from(audit_events)
            .where(audit_events.c.session_id == session_id, audit_events.c.object_id == receipt.plan_id)
        ).scalar_one()
    engine.dispose()

    assert plan_rows == 1
    assert draft_status == "committed"
    assert idempotency_rows == 1
    assert audit_rows == 1


def test_confirm_plan_replay_same_key_does_not_insert_a_second_plan():
    engine = _engine()
    with engine.begin() as connection:
        session_id, draft_id = _make_session_with_draft(connection)
        first = confirm_plan(
            connection,
            session_id=session_id,
            draft_id=draft_id,
            idempotency_key="req-replay",
            request_id=str(uuid4()),
        )
    with engine.begin() as connection:
        second = confirm_plan(
            connection,
            session_id=session_id,
            draft_id=draft_id,
            idempotency_key="req-replay",
            request_id=str(uuid4()),
        )

    with engine.connect() as connection:
        plan_rows = connection.execute(
            select(func.count()).select_from(plans).where(plans.c.draft_id == draft_id)
        ).scalar_one()
    engine.dispose()

    assert first.plan_id == second.plan_id
    assert plan_rows == 1


def test_confirm_plan_rejects_idempotency_key_reused_for_a_different_draft():
    engine = _engine()
    with engine.begin() as connection:
        session_id, first_draft = _make_session_with_draft(connection)
        confirm_plan(
            connection,
            session_id=session_id,
            draft_id=first_draft,
            idempotency_key="shared-key",
            request_id=str(uuid4()),
        )
        now = datetime.now(UTC)
        snapshot_id, second_draft = str(uuid4()), str(uuid4())
        connection.execute(
            financial_snapshots.insert().values(
                id=snapshot_id,
                session_id=session_id,
                version=2,
                as_of_date=date(2026, 11, 28),
                balance_vnd=35_000_000,
                reserve_vnd=15_000_000,
            )
        )
        connection.execute(
            drafts.insert().values(
                id=second_draft,
                session_id=session_id,
                base_snapshot_id=snapshot_id,
                base_version=1,
                kind="plan",
                result_json={"available_vnd": 1},
                status="pending",
                expires_at=now + timedelta(minutes=15),
            )
        )

    with pytest.raises(IdempotencyKeyConflict), engine.begin() as connection:
        confirm_plan(
            connection,
            session_id=session_id,
            draft_id=second_draft,
            idempotency_key="shared-key",
            request_id=str(uuid4()),
        )

    with engine.connect() as connection:
        second_draft_status = connection.execute(
            select(drafts.c.status).where(drafts.c.id == second_draft)
        ).scalar_one()
        plan_rows = connection.execute(
            select(func.count()).select_from(plans).where(plans.c.draft_id == second_draft)
        ).scalar_one()
    engine.dispose()

    assert second_draft_status == "pending"
    assert plan_rows == 0


def test_confirm_plan_rejects_stale_snapshot_and_writes_nothing():
    engine = _engine()
    with engine.begin() as connection:
        session_id, draft_id = _make_session_with_draft(connection, base_version=1)
        connection.execute(sessions.update().where(sessions.c.id == session_id).values(version=2))

    with pytest.raises(StaleSnapshot), engine.begin() as connection:
        confirm_plan(
            connection,
            session_id=session_id,
            draft_id=draft_id,
            idempotency_key="stale-req",
            request_id=str(uuid4()),
        )

    with engine.connect() as connection:
        draft_status = connection.execute(
            select(drafts.c.status).where(drafts.c.id == draft_id)
        ).scalar_one()
        plan_rows = connection.execute(
            select(func.count()).select_from(plans).where(plans.c.draft_id == draft_id)
        ).scalar_one()
        idempotency_rows = connection.execute(
            select(func.count())
            .select_from(idempotency)
            .where(idempotency.c.session_id == session_id, idempotency.c.request_key == "stale-req")
        ).scalar_one()
    engine.dispose()

    assert draft_status == "pending"
    assert plan_rows == 0
    assert idempotency_rows == 0


def test_confirm_plan_rejects_draft_from_another_session():
    engine = _engine()
    with engine.begin() as connection:
        _owner_session, draft_id = _make_session_with_draft(connection)
        other_session_id = str(uuid4())
        connection.execute(
            sessions.insert().values(
                id=other_session_id,
                token_hash=uuid4().hex + uuid4().hex,
                version=1,
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )

    with pytest.raises(DraftNotFound), engine.begin() as connection:
        confirm_plan(
            connection,
            session_id=other_session_id,
            draft_id=draft_id,
            idempotency_key="cross-session-req",
            request_id=str(uuid4()),
        )
    engine.dispose()


def test_seed_demo_session_is_idempotent_and_matches_frozen_fixture():
    engine = _engine()
    session_id, snapshot_id = str(uuid4()), str(uuid4())
    with engine.begin() as connection:
        first = seed_demo_session(connection, session_id=session_id, snapshot_id=snapshot_id)
    with engine.begin() as connection:
        second = seed_demo_session(connection, session_id=session_id, snapshot_id=snapshot_id)

    with engine.connect() as connection:
        session_rows = connection.execute(
            select(func.count()).select_from(sessions).where(sessions.c.id == session_id)
        ).scalar_one()
        snapshot = connection.execute(
            select(financial_snapshots.c.balance_vnd, financial_snapshots.c.reserve_vnd).where(
                financial_snapshots.c.id == snapshot_id
            )
        ).one()
    engine.dispose()

    assert session_rows == 1
    assert second.session_id == first.session_id
    assert snapshot.balance_vnd == 35_000_000
    assert snapshot.reserve_vnd == 15_000_000
