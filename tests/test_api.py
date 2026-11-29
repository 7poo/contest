"""Route-level tests for the PostgreSQL-schema-backed API (B04).

Runs against a SQLite file via the same SQLAlchemy table definitions in
`db_schema.py` -- fast and Docker-free, proving routing/validation/ownership
logic. It is deliberately NOT treated as proof of PostgreSQL locking/
transaction semantics; that proof is `tests/test_db.py` and
`tests/test_postgres_schema.py` against a real PostgreSQL container. See
`HANDOFF.md`'s B04 entry for why this split is deliberate.
"""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import fintwin.app as app_module
import pytest
from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.db_schema import (
    demo_datasets,
    drafts,
    idempotency,
    ledger_transactions,
    scenarios,
)
from fintwin.db_schema import sessions as sessions_table
from fintwin.finance import CashItem, Snapshot
from fintwin.optimizer import GoalSpec, optimize_goals
from fintwin.repository import list_audit_events
from sqlalchemy import create_engine, delete, insert, select, update


def _db_url(tmp_path, name="test.db"):
    return f"sqlite+pysqlite:///{tmp_path / name}"


def client(tmp_path, name="test.db"):
    return TestClient(create_app(_db_url(tmp_path, name)))


def session(api):
    data = api.post("/demo/session").json()
    return data, {"Authorization": f"Bearer {data['token']}"}


def purchase():
    return {
        "amount_vnd": 25_000_000,
        "payment_type": "cash",
        "purchase_date": "2026-11-28",
        "horizon_date": "2026-11-30",
    }


def profile_draft_body(profile, **overrides):
    body = {
        "balance_vnd": profile["balance_vnd"],
        "reserve_vnd": profile["reserve_vnd"],
        "as_of": profile["as_of"],
        "items": profile["items"],
        "goals": profile["goals"],
        "base_snapshot_id": profile["snapshot_id"],
        "base_version": profile["version"],
    }
    body.update(overrides)
    return body


def plan_draft_body(scenario, profile, **overrides):
    """B07.1 wire shape: a plan draft is built from a stored `scenario_id`,
    never a resent money field."""
    body = {
        "scenario_id": scenario["scenario_id"],
        "note": "",
        "base_snapshot_id": profile["snapshot_id"],
        "base_version": profile["version"],
    }
    body.update(overrides)
    return body


def _month_offset(month_start, offset):
    month_index = month_start.year * 12 + month_start.month - 1 + offset
    return month_start.replace(year=month_index // 12, month=month_index % 12 + 1, day=1)


def _set_ledger_monthly_totals(tmp_path, session_id, incomes, expenses, name="test.db"):
    """Overwrite every complete ledger month's income/expense totals with one
    fixed pair each, the same direct-DB fixture pattern
    `tests/test_ledger_forecast.py::_replace_monthly_totals` uses -- needed
    because `forecast_ledger()`'s median-of-last-3-months baseline has no
    request parameter a route caller could use to pick a baseline value;
    the only way to make its output deterministic for a route-level test is
    to control the ledger rows it reads directly."""
    assert len(incomes) == len(expenses)
    engine = create_engine(_db_url(tmp_path, name))
    with engine.begin() as connection:
        dataset = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == session_id)
        ).mappings().one()
        connection.execute(
            delete(ledger_transactions).where(
                ledger_transactions.c.session_id == session_id,
                ledger_transactions.c.dataset_id == dataset["id"],
            )
        )
        for index, (income, expense) in enumerate(zip(incomes, expenses, strict=True)):
            month = _month_offset(dataset["history_start"], index)
            for direction, amount, category in (
                ("income", income, "salary"),
                ("expense", expense, "housing"),
            ):
                if amount == 0:
                    continue
                connection.execute(
                    insert(ledger_transactions).values(
                        id=str(uuid4()),
                        session_id=session_id,
                        dataset_id=dataset["id"],
                        row_key=f"fixture-{index}-{direction}",
                        transaction_date=month,
                        direction=direction,
                        amount_vnd=amount,
                        category=category,
                        label=f"fixture {direction}",
                    )
                )
    engine.dispose()


def _shrink_ledger_history(tmp_path, session_id, history_start, name="test.db"):
    """Force InsufficientLedgerHistoryError (same pattern as
    `tests/test_ledger_forecast.py::test_missing_manifest_and_short_history_
    have_typed_errors`): moving `history_start` forward leaves fewer than
    the four complete months `forecast_ledger()` requires."""
    engine = create_engine(_db_url(tmp_path, name))
    with engine.begin() as connection:
        connection.execute(
            update(demo_datasets)
            .where(demo_datasets.c.session_id == session_id)
            .values(history_start=history_start)
        )
    engine.dispose()


def audit_rows(tmp_path, session_id, name="test.db"):
    engine = create_engine(_db_url(tmp_path, name))
    with engine.connect() as connection:
        rows = list_audit_events(connection, session_id=session_id, limit=200)
    engine.dispose()
    return rows


def plan_draft_count(tmp_path, session_id, name="test.db"):
    engine = create_engine(_db_url(tmp_path, name))
    with engine.connect() as connection:
        rows = connection.execute(
            select(drafts.c.id).where(
                drafts.c.session_id == session_id,
                drafts.c.kind == "plan",
            )
        ).all()
    engine.dispose()
    return len(rows)


# --- B04.1: session identity, isolation, TTL -------------------------------


def test_health_and_session_isolation(tmp_path):
    api = client(tmp_path)
    assert api.get("/health").json() == {"status": "ok"}
    _, first = session(api)
    _, second = session(api)
    assert api.get("/profile").status_code == 401
    assert api.get("/profile", headers=first).json()["balance_vnd"] == 35_000_000

    draft = api.post(
        "/profile/drafts",
        headers=first,
        json=profile_draft_body(api.get("/profile", headers=first).json(), balance_vnd=10_000_000),
    ).json()
    api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=first | {"Idempotency-Key": "iso-1"},
    )
    # Session A's committed edit must never leak into session B's snapshot.
    assert api.get("/profile", headers=second).json()["balance_vnd"] == 35_000_000
    assert api.get("/profile", headers=first).json()["balance_vnd"] == 10_000_000


def test_wrong_and_malformed_token_rejected(tmp_path):
    api = client(tmp_path)
    assert api.get("/profile", headers={"Authorization": "Bearer not-a-real-token"}).status_code == 401
    assert api.get("/profile", headers={"Authorization": "not-bearer-scheme"}).status_code == 401


def test_expired_session_is_rejected(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    demo, headers = session(api)
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            sessions_table.update()
            .where(sessions_table.c.id == demo["session_id"])
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    engine.dispose()
    assert api.get("/profile", headers=headers).status_code == 401


def test_demo_session_creation_is_rate_limited(tmp_path, monkeypatch):
    monkeypatch.setenv("FINTWIN_DEMO_SESSION_RATE_LIMIT", "3")
    monkeypatch.setenv("FINTWIN_DEMO_SESSION_RATE_WINDOW_S", "60")
    api = client(tmp_path)
    statuses = [api.post("/demo/session").status_code for _ in range(4)]
    assert statuses[:3] == [200, 200, 200]
    assert statuses[3] == 429


def test_rate_limit_ignores_x_forwarded_for_by_default(tmp_path, monkeypatch):
    """With FINTWIN_TRUST_PROXY_HEADERS unset (the default), a client cannot
    bypass the per-IP limit by sending a fresh X-Forwarded-For on every
    request -- TestClient's raw socket IP is used regardless, exactly as
    before this header was ever inspected."""
    monkeypatch.setenv("FINTWIN_DEMO_SESSION_RATE_LIMIT", "3")
    monkeypatch.setenv("FINTWIN_DEMO_SESSION_RATE_WINDOW_S", "60")
    monkeypatch.delenv("FINTWIN_TRUST_PROXY_HEADERS", raising=False)
    api = client(tmp_path)
    statuses = [
        api.post("/demo/session", headers={"X-Forwarded-For": f"1.2.3.{i}"}).status_code
        for i in range(4)
    ]
    assert statuses[:3] == [200, 200, 200]
    assert statuses[3] == 429


def test_rate_limit_trusts_x_forwarded_for_when_enabled(tmp_path, monkeypatch):
    """With the trust flag explicitly on (only correct behind a real reverse
    proxy that itself sets this header), the limiter keys off the first
    X-Forwarded-For entry instead of the raw socket IP -- which in a real
    deployment would be the proxy's own IP, shared across every real
    client, and would otherwise rate-limit everyone together."""
    monkeypatch.setenv("FINTWIN_DEMO_SESSION_RATE_LIMIT", "3")
    monkeypatch.setenv("FINTWIN_DEMO_SESSION_RATE_WINDOW_S", "60")
    monkeypatch.setenv("FINTWIN_TRUST_PROXY_HEADERS", "1")
    api = client(tmp_path)

    # Three requests from the same forwarded client (simulating a proxy that
    # itself set this header) exhaust that client's bucket...
    same_client = [
        api.post(
            "/demo/session",
            headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.1"},
        ).status_code
        for _ in range(4)
    ]
    assert same_client[:3] == [200, 200, 200]
    assert same_client[3] == 429

    # ...while a different forwarded client (still behind the same raw
    # socket IP, as all TestClient requests are) is not blocked, proving the
    # limiter is keying on the forwarded value, not the raw socket IP.
    other_client = api.post(
        "/demo/session", headers={"X-Forwarded-For": "203.0.113.42"}
    )
    assert other_client.status_code == 200


# --- old direct-write route is gone (B04.3) --------------------------------


def test_patch_profile_route_removed(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    resp = api.patch("/profile", headers=headers, json={"balance_vnd": 1})
    assert resp.status_code in (404, 405)
    # No write should have happened through any back door.
    assert api.get("/profile", headers=headers).json()["balance_vnd"] == 35_000_000


# --- B04.2/B04.3: profile draft -> confirm ----------------------------------


def test_profile_draft_does_not_change_profile_until_confirmed(tmp_path):
    """The "missing FE click" case: a draft alone must never mutate state."""
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    draft = api.post(
        "/profile/drafts",
        headers=headers,
        json=profile_draft_body(profile, balance_vnd=1_000_000),
    ).json()
    assert draft["status"] == "pending"
    # No confirm call happens here -- simulates a user who never tapped confirm.
    unchanged = api.get("/profile", headers=headers).json()
    assert unchanged["balance_vnd"] == 35_000_000
    assert unchanged["version"] == profile["version"]


def test_profile_confirm_bumps_version_once_and_replays_idempotently(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    draft = api.post(
        "/profile/drafts",
        headers=headers,
        json=profile_draft_body(profile, balance_vnd=5_000_000),
    ).json()
    confirm_headers = headers | {"Idempotency-Key": "profile-req-1"}
    first = api.post(f"/profile/drafts/{draft['draft_id']}/confirm", headers=confirm_headers)
    second = api.post(f"/profile/drafts/{draft['draft_id']}/confirm", headers=confirm_headers)
    assert first.status_code == second.status_code == 200
    assert first.json()["profile_snapshot_id"] == second.json()["profile_snapshot_id"]
    assert first.json()["version"] == profile["version"] + 1
    # Literal replay (B07.2 fix): the whole receipt, including committed_at,
    # must be identical -- previously this was recomputed fresh on every
    # call, so a replay silently returned a different timestamp.
    assert first.json() == second.json()

    after = api.get("/profile", headers=headers).json()
    assert after["balance_vnd"] == 5_000_000
    assert after["version"] == profile["version"] + 1


def test_profile_confirm_twice_with_new_key_is_rejected_not_double_applied(tmp_path):
    """Double-confirm with a *different* idempotency key must not re-apply."""
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    draft = api.post(
        "/profile/drafts",
        headers=headers,
        json=profile_draft_body(profile, balance_vnd=5_000_000),
    ).json()
    first = api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "profile-req-a"},
    )
    assert first.status_code == 200
    second = api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "profile-req-b"},
    )
    assert second.status_code == 409
    after = api.get("/profile", headers=headers).json()
    assert after["version"] == profile["version"] + 1  # bumped exactly once


def test_profile_draft_stale_base_version_rejected_at_creation_and_confirm(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()

    # Reject a draft built from an already-stale base at creation time.
    stale_create = api.post(
        "/profile/drafts",
        headers=headers,
        json=profile_draft_body(profile, base_version=profile["version"] + 1),
    )
    assert stale_create.status_code == 409

    # Build a legitimate draft, then let the profile move underneath it.
    draft = api.post(
        "/profile/drafts", headers=headers, json=profile_draft_body(profile)
    ).json()
    mover = api.post(
        "/profile/drafts",
        headers=headers,
        json=profile_draft_body(profile, reserve_vnd=20_000_000),
    ).json()
    api.post(
        f"/profile/drafts/{mover['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "mover-req"},
    )
    stale_confirm = api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "stale-confirm-req"},
    )
    assert stale_confirm.status_code == 409


def test_other_session_cannot_see_or_confirm_a_profile_draft(tmp_path):
    api = client(tmp_path)
    _, first = session(api)
    _, second = session(api)
    profile = api.get("/profile", headers=first).json()
    draft = api.post(
        "/profile/drafts", headers=first, json=profile_draft_body(profile, balance_vnd=1)
    ).json()
    resp = api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=second | {"Idempotency-Key": "cross-session"},
    )
    assert resp.status_code == 404


def test_plan_draft_id_cannot_be_confirmed_through_profile_route_and_vice_versa(tmp_path):
    """Drafts of different kinds must never be confirmable through the wrong route."""
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    scenario = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    plan_draft = api.post(
        "/plans/drafts", headers=headers, json=plan_draft_body(scenario, profile)
    ).json()
    profile_draft = api.post(
        "/profile/drafts", headers=headers, json=profile_draft_body(profile)
    ).json()

    assert (
        api.post(
            f"/profile/drafts/{plan_draft['draft_id']}/confirm",
            headers=headers | {"Idempotency-Key": "wrong-kind-1"},
        ).status_code
        == 404
    )
    assert (
        api.post(
            f"/plans/{profile_draft['draft_id']}/confirm",
            headers=headers | {"Idempotency-Key": "wrong-kind-2"},
        ).status_code
        == 404
    )


# --- B04.4: plan draft/confirm (existing invariants, re-proven on new store) -


def test_plan_draft_confirm_once_and_stale_version(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    scenario = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    draft = api.post("/plans/drafts", headers=headers, json=plan_draft_body(scenario, profile)).json()
    assert draft["status"] == "pending"
    assert api.get("/plans", headers=headers).json()["plans"] == []  # missing-click case

    confirm_headers = headers | {"Idempotency-Key": "request-1"}
    first = api.post(f"/plans/{draft['draft_id']}/confirm", headers=confirm_headers)
    second = api.post(f"/plans/{draft['draft_id']}/confirm", headers=confirm_headers)
    assert first.status_code == second.status_code == 200
    assert first.json()["plan_id"] == second.json()["plan_id"]
    # Literal replay: not just the plan id, the *whole* receipt, including a
    # timestamp that must come from the stored receipt, not a freshly
    # computed "now" (B07.2 fix -- see HANDOFF.md).
    assert first.json() == second.json()
    assert len(api.get("/plans", headers=headers).json()["plans"]) == 1

    stale_scenario = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    stale = api.post(
        "/plans/drafts", headers=headers, json=plan_draft_body(stale_scenario, profile)
    ).json()
    profile2 = api.get("/profile", headers=headers).json()
    mover = api.post(
        "/profile/drafts",
        headers=headers,
        json=profile_draft_body(profile2, reserve_vnd=20_000_000),
    ).json()
    api.post(
        f"/profile/drafts/{mover['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "mover-req-2"},
    )
    assert (
        api.post(
            f"/plans/{stale['draft_id']}/confirm",
            headers=headers | {"Idempotency-Key": "request-2"},
        ).status_code
        == 409
    )


def test_plan_draft_double_confirm_with_new_key_is_rejected(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    scenario = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    draft = api.post("/plans/drafts", headers=headers, json=plan_draft_body(scenario, profile)).json()
    first = api.post(
        f"/plans/{draft['draft_id']}/confirm", headers=headers | {"Idempotency-Key": "plan-a"}
    )
    assert first.status_code == 200
    second = api.post(
        f"/plans/{draft['draft_id']}/confirm", headers=headers | {"Idempotency-Key": "plan-b"}
    )
    assert second.status_code == 409
    assert len(api.get("/plans", headers=headers).json()["plans"]) == 1


def test_other_session_cannot_confirm_and_missing_fees_rejected(tmp_path):
    api = client(tmp_path)
    _, first = session(api)
    _, second = session(api)
    first_profile = api.get("/profile", headers=first).json()
    scenario = api.post("/tools/simulate-purchase", headers=first, json=purchase()).json()
    draft = api.post(
        "/plans/drafts", headers=first, json=plan_draft_body(scenario, first_profile)
    ).json()
    assert (
        api.post(
            f"/plans/{draft['draft_id']}/confirm", headers=second | {"Idempotency-Key": "cross"}
        ).status_code
        == 404
    )
    installment = purchase() | {
        "payment_type": "installment",
        "term_months": 12,
        "first_due_date": "2026-12-01",
    }
    assert api.post("/tools/simulate-purchase", headers=first, json=installment).status_code == 422


def test_financial_tool_uses_authenticated_session_snapshot(tmp_path):
    api = client(tmp_path)
    first_session, first_headers = session(api)
    second_session, second_headers = session(api)
    profile = api.get("/profile", headers=first_headers).json()
    draft = api.post(
        "/profile/drafts",
        headers=first_headers,
        json=profile_draft_body(profile, balance_vnd=10_000_000),
    ).json()
    api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=first_headers | {"Idempotency-Key": "fin-tool-req"},
    )

    request = {"horizon_date": "2026-11-30"}
    first = api.post("/tools/safe-to-spend", headers=first_headers, json=request)
    second = api.post("/tools/safe-to-spend", headers=second_headers, json=request)

    assert first.status_code == second.status_code == 200
    assert first.json()["snapshot_id"] != first_session["snapshot_id"]
    assert first.json()["available_vnd"] == 0
    assert first.json()["shortfall_vnd"] == 13_000_000
    assert second.json()["snapshot_id"] == second_session["snapshot_id"]
    assert second.json()["available_vnd"] == 12_000_000
    assert second.json()["shortfall_vnd"] == 0


# --- B04.4: untrusted input (transcript/CSV/OCR-shaped payloads) -----------


def test_untrusted_profile_draft_input_is_rejected_at_the_boundary(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()

    # A string where an int VND amount belongs (e.g. mis-parsed OCR/CSV cell).
    bad_amount_type = profile_draft_body(
        profile, items=[{**profile["items"][0], "amount_vnd": "8,000,000"}]
    )
    assert api.post("/profile/drafts", headers=headers, json=bad_amount_type).status_code == 422

    # Negative/zero amount.
    bad_amount_value = profile_draft_body(
        profile, items=[{**profile["items"][0], "amount_vnd": -1}]
    )
    assert api.post("/profile/drafts", headers=headers, json=bad_amount_value).status_code == 422

    # Unknown cashflow kind (free-text transcript guess leaking through).
    bad_kind = profile_draft_body(
        profile, items=[{**profile["items"][0], "kind": "transfer"}]
    )
    assert api.post("/profile/drafts", headers=headers, json=bad_kind).status_code == 422

    # due_date before as_of.
    bad_date = profile_draft_body(
        profile, items=[{**profile["items"][0], "due_date": "2000-01-01"}]
    )
    assert api.post("/profile/drafts", headers=headers, json=bad_date).status_code == 422

    # Unbounded recurrence value.
    bad_recurrence = profile_draft_body(
        profile, items=[{**profile["items"][0], "recurrence": "daily"}]
    )
    assert api.post("/profile/drafts", headers=headers, json=bad_recurrence).status_code == 422

    # Goal funded beyond target (e.g. a bad OCR total).
    bad_goal = profile_draft_body(
        profile,
        goals=[
            {
                "name": "demo emergency top-up",
                "target_vnd": 1_000_000,
                "funded_vnd": 2_000_000,
                "deadline": "2027-11-28",
                "priority": 3,
                "hard_deadline": False,
            }
        ],
    )
    assert api.post("/profile/drafts", headers=headers, json=bad_goal).status_code == 422

    # Priority out of the 1..5 band.
    bad_priority = profile_draft_body(
        profile,
        goals=[
            {
                "name": "demo emergency top-up",
                "target_vnd": 1_000_000,
                "funded_vnd": 0,
                "deadline": "2027-11-28",
                "priority": 99,
                "hard_deadline": False,
            }
        ],
    )
    assert api.post("/profile/drafts", headers=headers, json=bad_priority).status_code == 422

    # Over the bounded item-count ceiling.
    too_many_items = profile_draft_body(
        profile, items=[{**profile["items"][0], "due_date": "2026-11-29"} for _ in range(201)]
    )
    assert api.post("/profile/drafts", headers=headers, json=too_many_items).status_code == 422

    # Nothing from the rejected attempts should have changed the live profile.
    assert api.get("/profile", headers=headers).json()["balance_vnd"] == 35_000_000


def test_untrusted_purchase_input_is_rejected_at_the_boundary(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    # A string amount, as a voice transcript might mis-transcribe digits.
    bad = purchase() | {"amount_vnd": "25000000"}
    assert api.post("/tools/simulate-purchase", headers=headers, json=bad).status_code == 422
    # Absurd amount above the bounded ceiling.
    too_big = purchase() | {"amount_vnd": 10**15}
    assert api.post("/tools/simulate-purchase", headers=headers, json=too_big).status_code == 422


# --- B05.1: recurrence expansion reaches the live API, not just finance.py -


def test_financial_tools_expand_monthly_recurrence_past_first_occurrence(tmp_path):
    """Same hand-computed numbers as test_finance.py's
    test_monthly_recurrence_expands_past_the_first_occurrence, but through
    the DB-backed route (`_finance_snapshot()` reading the seeded
    `cashflow_items` rows, whose `recurrence='monthly'` columns are exactly
    the documented B04/B05.1 gap): 35,000,000 start - 8,000,000 one-off +
    6 salary occurrences (20,000,000 each, 2026-12-01..2027-05-01) -
    5 essentials occurrences (12,000,000 each, 2026-12-15..2027-04-15) =
    87,000,000 at horizon 2027-05-01; minimum balance along the way stays
    27,000,000 (right after the one-off expense), so available_vnd/
    shortfall_vnd are unchanged from the short-horizon fixture.
    """
    api = client(tmp_path)
    _, headers = session(api)
    horizon = {"horizon_date": "2027-05-01"}

    safe = api.post("/tools/safe-to-spend", headers=headers, json=horizon).json()
    assert safe["available_vnd"] == 12_000_000
    assert safe["shortfall_vnd"] == 0
    assert safe["minimum_balance_vnd"] == 27_000_000
    assert safe["series"][-1]["balance_vnd"] == 87_000_000
    assert len(safe["series"]) == 13  # start + 1 one-off + 6 salary + 5 essentials


# --- B05.2: POST /tools/financial-summary -----------------------------------


def test_financial_summary_matches_frozen_fixture(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    resp = api.post(
        "/tools/financial-summary", headers=headers, json={"horizon_date": "2026-11-30"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["balance_vnd"] == 35_000_000
    assert body["reserve_vnd"] == 15_000_000
    assert body["available_vnd"] == 12_000_000
    assert body["shortfall_vnd"] == 0
    assert body["minimum_balance_vnd"] == 27_000_000
    assert body["as_of"] == "2026-11-28"
    assert isinstance(body["series"], list) and len(body["series"]) > 0
    assert "snapshot_id" in body


def test_financial_summary_expands_recurrence_same_as_safe_to_spend(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    horizon = {"horizon_date": "2027-05-01"}
    summary = api.post("/tools/financial-summary", headers=headers, json=horizon).json()
    safe = api.post("/tools/safe-to-spend", headers=headers, json=horizon).json()
    assert summary["available_vnd"] == safe["available_vnd"] == 12_000_000
    assert summary["shortfall_vnd"] == safe["shortfall_vnd"] == 0
    assert summary["minimum_balance_vnd"] == safe["minimum_balance_vnd"] == 27_000_000


# --- B05.3: POST /tools/simulate-purchase persists a scenario --------------


def test_simulate_purchase_returns_scenario_id_and_reserve_shortfall(tmp_path):
    """The contract's own stated check: a 25,000,000 cash purchase against
    the frozen fixture must show a 13,000,000 reserve shortfall (35,000,000
    - 8,000,000 pre-salary - 25,000,000 purchase = 2,000,000 minimum
    balance; 2,000,000 - 15,000,000 reserve = -13,000,000)."""
    api = client(tmp_path)
    _, headers = session(api)
    resp = api.post("/tools/simulate-purchase", headers=headers, json=purchase())
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["reserve_shortfall_vnd"] == 13_000_000
    assert body["result"]["minimum_balance_vnd"] == 2_000_000
    assert body["assumptions"]["amount_vnd"] == 25_000_000
    assert body["assumptions"]["horizon_date"] == "2026-11-30"
    assert body.get("scenario_id")
    assert body.get("snapshot_id")
    assert "created_at" in body


def test_simulate_purchase_missing_installment_fee_never_stores_a_scenario(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    installment = purchase() | {
        "payment_type": "installment",
        "term_months": 12,
        "first_due_date": "2026-12-01",
        # total_fees_vnd deliberately omitted -- must 422, never guess a fee.
    }
    resp = api.post("/tools/simulate-purchase", headers=headers, json=installment)
    assert resp.status_code == 422


# --- B05.4: POST /tools/compare-options -------------------------------------


def test_compare_options_happy_path_describes_assumptions(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    cash = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    installment_body = purchase() | {
        "payment_type": "installment",
        "term_months": 12,
        "first_due_date": "2026-12-01",
        "total_fees_vnd": 2_000_000,
        "horizon_date": "2026-11-30",
    }
    installment = api.post(
        "/tools/simulate-purchase", headers=headers, json=installment_body
    ).json()

    resp = api.post(
        "/tools/compare-options",
        headers=headers,
        json={
            "scenario_ids": [cash["scenario_id"], installment["scenario_id"]],
            "horizon_date": "2026-11-30",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["snapshot_id"] == cash["snapshot_id"]
    assert {opt["scenario_id"] for opt in body["options"]} == {
        cash["scenario_id"],
        installment["scenario_id"],
    }
    assert isinstance(body["assumptions_note"], str) and body["assumptions_note"]


def test_compare_options_rejects_other_sessions_scenario(tmp_path):
    api = client(tmp_path)
    _, first = session(api)
    _, second = session(api)
    mine = api.post("/tools/simulate-purchase", headers=first, json=purchase()).json()
    theirs = api.post("/tools/simulate-purchase", headers=second, json=purchase()).json()
    resp = api.post(
        "/tools/compare-options",
        headers=first,
        json={
            "scenario_ids": [mine["scenario_id"], theirs["scenario_id"]],
            "horizon_date": "2026-11-30",
        },
    )
    assert resp.status_code == 404


def test_compare_options_rejects_mismatched_horizon(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    short = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    longer_body = purchase() | {"horizon_date": "2027-05-01"}
    longer = api.post("/tools/simulate-purchase", headers=headers, json=longer_body).json()
    resp = api.post(
        "/tools/compare-options",
        headers=headers,
        json={
            "scenario_ids": [short["scenario_id"], longer["scenario_id"]],
            "horizon_date": "2026-11-30",
        },
    )
    assert resp.status_code == 409


# --- B06: POST /tools/optimize-goals ----------------------------------------


def _single_goal_profile_draft(profile, **goal_overrides):
    goal = {
        "name": "clean room fixture goal",
        "target_vnd": 30_000_000,
        "funded_vnd": 0,
        "deadline": "2027-01-01",
        "priority": 1,
        "hard_deadline": False,
    }
    goal.update(goal_overrides)
    return profile_draft_body(
        profile, balance_vnd=50_000_000, reserve_vnd=10_000_000, items=[], goals=[goal]
    )


def test_optimize_goals_returns_scenario_and_matches_hand_verified_allocation(tmp_path):
    """Route-level wiring proof for the pure-function case already hand-
    verified in `tests/test_optimizer.py`
    (`test_feasible_case_splits_scarce_headroom_by_priority_weighted_fraction`'s
    sibling fixture, trimmed to one goal): balance 50,000,000, reserve
    10,000,000, no cashflow items -> headroom flat at 40,000,000, well
    above the single goal's 30,000,000 shortfall, so it should be funded
    in full."""
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    draft = api.post(
        "/profile/drafts", headers=headers, json=_single_goal_profile_draft(profile)
    ).json()
    api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "optimize-goals-setup"},
    )
    goal_id = api.get("/profile", headers=headers).json()["goals"][0]["id"]

    resp = api.post(
        "/tools/optimize-goals", headers=headers, json={"horizon_date": "2027-01-01"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["feasible"] is True
    assert body["result"]["allocation"] == {goal_id: 30_000_000}
    assert body["result"]["unmet_goals"] == []
    assert body["assumptions"]["horizon_date"] == "2027-01-01"
    assert body.get("scenario_id")
    assert body.get("snapshot_id")
    assert "created_at" in body


def test_optimize_goals_rejects_horizon_before_as_of(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    resp = api.post(
        "/tools/optimize-goals", headers=headers, json={"horizon_date": "2000-01-01"}
    )
    assert resp.status_code == 422


def test_optimization_scenario_can_be_compared_against_a_purchase_scenario(tmp_path):
    """B06.3: an optimizer result is stored as a `kind='optimization'`
    scenario and must flow through `/tools/compare-options` exactly like
    any other scenario -- no special-casing by kind."""
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    draft = api.post(
        "/profile/drafts", headers=headers, json=_single_goal_profile_draft(profile)
    ).json()
    api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "optimize-goals-compare-setup"},
    )

    optimization = api.post(
        "/tools/optimize-goals", headers=headers, json={"horizon_date": "2027-01-01"}
    ).json()
    purchase_body = purchase() | {
        "amount_vnd": 1_000_000,
        "horizon_date": "2027-01-01",
    }
    purchase_scenario = api.post(
        "/tools/simulate-purchase", headers=headers, json=purchase_body
    ).json()

    resp = api.post(
        "/tools/compare-options",
        headers=headers,
        json={
            "scenario_ids": [optimization["scenario_id"], purchase_scenario["scenario_id"]],
            "horizon_date": "2027-01-01",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert {opt["scenario_id"] for opt in body["options"]} == {
        optimization["scenario_id"],
        purchase_scenario["scenario_id"],
    }


def test_compare_options_rejects_mismatched_snapshot(tmp_path):
    """Confirming a profile edit moves the session to a new snapshot; a
    scenario simulated against the old snapshot must not be comparable
    alongside one simulated after the edit, even in the same session."""
    api = client(tmp_path)
    _, headers = session(api)
    before = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()

    profile = api.get("/profile", headers=headers).json()
    draft = api.post(
        "/profile/drafts",
        headers=headers,
        json=profile_draft_body(profile, balance_vnd=50_000_000),
    ).json()
    api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "compare-snapshot-move"},
    )

    after = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    assert before["snapshot_id"] != after["snapshot_id"]

    resp = api.post(
        "/tools/compare-options",
        headers=headers,
        json={
            "scenario_ids": [before["scenario_id"], after["scenario_id"]],
            "horizon_date": "2026-11-30",
        },
    )
    assert resp.status_code == 409


# --- B07.1: POST /plans/drafts is scenario_id-based (v0.2 hard cutover) ----


def test_plan_draft_rejects_scenario_owned_by_another_session(tmp_path):
    api = client(tmp_path)
    _, first = session(api)
    _, second = session(api)
    their_scenario = api.post("/tools/simulate-purchase", headers=second, json=purchase()).json()
    my_profile = api.get("/profile", headers=first).json()
    resp = api.post(
        "/plans/drafts", headers=first, json=plan_draft_body(their_scenario, my_profile)
    )
    assert resp.status_code == 404


def test_plan_draft_rejects_scenario_from_a_stale_snapshot(tmp_path):
    """A scenario simulated before a profile edit must not be usable to build
    a plan draft once the profile has moved on to a new snapshot -- 409 at
    creation, not a silently wrong preview."""
    api = client(tmp_path)
    _, headers = session(api)
    old_profile = api.get("/profile", headers=headers).json()
    scenario = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()

    draft = api.post(
        "/profile/drafts",
        headers=headers,
        json=profile_draft_body(old_profile, balance_vnd=50_000_000),
    ).json()
    api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "move-snapshot"},
    )
    new_profile = api.get("/profile", headers=headers).json()
    assert new_profile["snapshot_id"] != old_profile["snapshot_id"]

    resp = api.post(
        "/plans/drafts", headers=headers, json=plan_draft_body(scenario, new_profile)
    )
    assert resp.status_code == 409


def test_plan_draft_rejects_stale_base_version_at_creation(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    scenario = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    resp = api.post(
        "/plans/drafts",
        headers=headers,
        json=plan_draft_body(scenario, profile, base_version=profile["version"] + 1),
    )
    assert resp.status_code == 409


def test_plan_draft_preview_is_rederived_from_the_stored_scenario(tmp_path):
    """The request only ever carries scenario_id/base_snapshot_id/base_version
    -- no money field -- so there is nothing for an untrusted caller to
    tamper with; the preview is derived purely from the stored scenario."""
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    scenario = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    draft = api.post(
        "/plans/drafts", headers=headers, json=plan_draft_body(scenario, profile)
    ).json()
    assert draft["status"] == "pending"
    assert draft["preview"]["scenario_id"] == scenario["scenario_id"]
    assert draft["preview"]["result"] == scenario["result"]


def _single_goal_optimization_scenario(
    api,
    headers,
    *,
    horizon="2027-01-01",
    balance_vnd=50_000_000,
    reserve_vnd=10_000_000,
    goal_overrides=None,
):
    profile = api.get("/profile", headers=headers).json()
    goal = {
        "name": "plan draft forecast gate fixture",
        "target_vnd": 30_000_000,
        "funded_vnd": 0,
        "deadline": horizon,
        "priority": 1,
        "hard_deadline": False,
    }
    goal.update(goal_overrides or {})
    setup = api.post(
        "/profile/drafts",
        headers=headers,
        json=profile_draft_body(
            profile,
            balance_vnd=balance_vnd,
            reserve_vnd=reserve_vnd,
            items=[],
            goals=[goal],
        ),
    )
    assert setup.status_code == 200
    api.post(
        f"/profile/drafts/{setup.json()['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": f"forecast-gate-setup-{horizon}"},
    )
    profile = api.get("/profile", headers=headers).json()
    optimization = api.post(
        "/tools/optimize-goals", headers=headers, json={"horizon_date": horizon}
    )
    assert optimization.status_code == 200
    return profile, optimization.json()


def test_plan_draft_risk_checks_optimization_without_optional_forecast_month(tmp_path):
    """The actual draft path must calculate forecast risk even when the
    optimization tool caller omitted its optional forecast month."""
    api = client(tmp_path)
    data, headers = session(api)
    _set_ledger_monthly_totals(
        tmp_path, data["session_id"], [20_000_000] * 12, [5_000_000] * 12
    )
    profile, optimization = _single_goal_optimization_scenario(api, headers)
    assert "forecast_risk_checked" not in optimization["result"]
    assert "forecast_month_start" not in optimization["assumptions"]

    draft = api.post(
        "/plans/drafts",
        headers=headers,
        json=plan_draft_body(optimization, profile),
    )
    assert draft.status_code == 200
    checked_result = draft.json()["preview"]["result"]
    assert checked_result["forecast_risk_checked"] is True
    assert checked_result["forecast_stress_breach"] is False
    assert checked_result["forecast_month_start"] == "2026-12-01"
    assert checked_result["allocation"] == optimization["result"]["allocation"]
    assert plan_draft_count(tmp_path, data["session_id"]) == 1


def test_plan_draft_does_not_insert_if_profile_version_moves_during_forecast_check(
    tmp_path, monkeypatch
):
    api = client(tmp_path)
    data, headers = session(api)
    profile, optimization = _single_goal_optimization_scenario(api, headers)
    original_builder = app_module._build_monthly_forecast

    def move_profile_version(connection, session_id, snapshot):
        result = original_builder(connection, session_id, snapshot)
        connection.execute(
            update(sessions_table)
            .where(sessions_table.c.id == session_id)
            .values(version=sessions_table.c.version + 1)
        )
        connection.commit()
        return result

    monkeypatch.setattr(app_module, "_build_monthly_forecast", move_profile_version)
    draft = api.post(
        "/plans/drafts",
        headers=headers,
        json=plan_draft_body(optimization, profile),
    )
    assert draft.status_code == 409
    assert "changed during draft validation" in draft.json()["detail"]
    assert plan_draft_count(tmp_path, data["session_id"]) == 0


def test_plan_draft_rejects_optimization_scenario_when_forecast_stress_breaches(tmp_path):
    api = client(tmp_path)
    data, headers = session(api)
    incomes = [20_000_000] * 12
    expenses = [18_000_000] * 9 + [500_000_000] * 3
    _set_ledger_monthly_totals(tmp_path, data["session_id"], incomes, expenses)
    profile = api.get("/profile", headers=headers).json()
    optimization = api.post(
        "/tools/optimize-goals", headers=headers, json={"horizon_date": "2027-11-28"}
    ).json()
    assert optimization["result"]["feasible"] is True
    assert "forecast_risk_checked" not in optimization["result"]

    draft = api.post(
        "/plans/drafts",
        headers=headers,
        json=plan_draft_body(optimization, profile),
    )
    assert draft.status_code == 409
    assert "forecast reserve stress" in draft.json()["detail"]
    assert plan_draft_count(tmp_path, data["session_id"]) == 0


def test_plan_draft_rechecks_integer_goal_allocation_on_forecast_stress_path(tmp_path):
    """The stress month itself passes the reserve floor, but applying the
    stored integer goal allocation at its later deadline would breach it."""
    api = client(tmp_path)
    data, headers = session(api)
    _set_ledger_monthly_totals(
        tmp_path, data["session_id"], [20_000_000] * 12, [58_000_000] * 12
    )
    profile, optimization = _single_goal_optimization_scenario(
        api, headers, balance_vnd=70_000_000
    )
    assert optimization["result"]["allocation"] == {
        profile["goals"][0]["id"]: 30_000_000
    }

    draft = api.post(
        "/plans/drafts",
        headers=headers,
        json=plan_draft_body(optimization, profile),
    )
    assert draft.status_code == 409
    assert "allocation would breach the reserve floor" in draft.json()["detail"]
    assert plan_draft_count(tmp_path, data["session_id"]) == 0


def test_plan_draft_rejects_optimization_horizon_that_ends_before_forecast_month(tmp_path):
    api = client(tmp_path)
    data, headers = session(api)
    profile, optimization = _single_goal_optimization_scenario(
        api,
        headers,
        horizon="2026-12-30",
        balance_vnd=70_000_000,
        goal_overrides={"target_vnd": 1_000_000},
    )

    draft = api.post(
        "/plans/drafts",
        headers=headers,
        json=plan_draft_body(optimization, profile),
    )
    assert draft.status_code == 422
    assert "full eligible month" in draft.json()["detail"]
    assert plan_draft_count(tmp_path, data["session_id"]) == 0


def test_plan_draft_fails_closed_when_optimization_forecast_is_unavailable(tmp_path):
    api = client(tmp_path)
    data, headers = session(api)
    _shrink_ledger_history(tmp_path, data["session_id"], date(2026, 8, 1))
    profile, optimization = _single_goal_optimization_scenario(api, headers)

    draft = api.post(
        "/plans/drafts",
        headers=headers,
        json=plan_draft_body(optimization, profile),
    )
    assert draft.status_code == 422
    assert "forecast risk check is unavailable" in draft.json()["detail"]
    assert plan_draft_count(tmp_path, data["session_id"]) == 0


def test_plan_draft_rejects_mismatched_or_malformed_optimization_allocation(tmp_path):
    api = client(tmp_path)
    data, headers = session(api)
    profile, optimization = _single_goal_optimization_scenario(api, headers)
    engine = create_engine(_db_url(tmp_path))
    result = optimization["result"]
    goal_id = profile["goals"][0]["id"]
    for invalid_allocation in (
        None,
        {},
        {"unexpected-goal-id": 30_000_000},
        {goal_id: 30_000_000.5},
    ):
        stored_result = dict(result)
        stored_result["allocation"] = invalid_allocation
        with engine.begin() as connection:
            connection.execute(
                update(scenarios)
                .where(scenarios.c.id == optimization["scenario_id"])
                .values(result_json=stored_result)
            )
        draft = api.post(
            "/plans/drafts",
            headers=headers,
            json=plan_draft_body(optimization, profile),
        )
        assert draft.status_code == 409
        assert plan_draft_count(tmp_path, data["session_id"]) == 0

    mismatched_assumptions = dict(optimization["assumptions"])
    mismatched_assumptions["forecast_month_start"] = "2026-11-01"
    with engine.begin() as connection:
        connection.execute(
            update(scenarios)
            .where(scenarios.c.id == optimization["scenario_id"])
            .values(
                assumptions_json=mismatched_assumptions,
                result_json=result,
            )
        )
    draft = api.post(
        "/plans/drafts",
        headers=headers,
        json=plan_draft_body(optimization, profile),
    )
    assert draft.status_code == 409
    assert "forecast month does not match" in draft.json()["detail"]
    assert plan_draft_count(tmp_path, data["session_id"]) == 0
    engine.dispose()


# --- B07.3: POST /plans/{plan_id}/restore-drafts ----------------------------


def test_restore_drafts_creates_new_pending_draft_and_confirm_appends_new_plan(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    scenario = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    draft = api.post(
        "/plans/drafts", headers=headers, json=plan_draft_body(scenario, profile)
    ).json()
    confirm = api.post(
        f"/plans/{draft['draft_id']}/confirm", headers=headers | {"Idempotency-Key": "orig-plan"}
    ).json()
    original_plan_id = confirm["plan_id"]
    original_plans = api.get("/plans", headers=headers).json()["plans"]
    assert len(original_plans) == 1
    assert original_plans[0]["previous_plan_id"] is None

    restore = api.post(f"/plans/{original_plan_id}/restore-drafts", headers=headers)
    assert restore.status_code == 200
    restore_body = restore.json()
    assert restore_body["status"] == "pending"

    # Not yet confirmed -- must not have appended anything, and the
    # original plan row must be untouched.
    assert api.get("/plans", headers=headers).json()["plans"] == original_plans

    restored_confirm = api.post(
        f"/plans/{restore_body['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "restore-confirm-1"},
    )
    assert restored_confirm.status_code == 200
    new_plan_id = restored_confirm.json()["plan_id"]
    assert new_plan_id != original_plan_id

    plans_after = api.get("/plans", headers=headers).json()["plans"]
    assert len(plans_after) == 2
    original_row = next(p for p in plans_after if p["id"] == original_plan_id)
    new_row = next(p for p in plans_after if p["id"] == new_plan_id)
    # The old plan row is append-only -- byte-identical to before the restore.
    assert original_row == original_plans[0]
    assert new_row["result"] == original_row["result"]
    assert new_row["previous_plan_id"] == original_plan_id


def test_restore_drafts_rejects_plan_from_another_session(tmp_path):
    api = client(tmp_path)
    _, first = session(api)
    _, second = session(api)
    profile = api.get("/profile", headers=first).json()
    scenario = api.post("/tools/simulate-purchase", headers=first, json=purchase()).json()
    draft = api.post(
        "/plans/drafts", headers=first, json=plan_draft_body(scenario, profile)
    ).json()
    confirm = api.post(
        f"/plans/{draft['draft_id']}/confirm", headers=first | {"Idempotency-Key": "owner-plan"}
    ).json()

    resp = api.post(f"/plans/{confirm['plan_id']}/restore-drafts", headers=second)
    assert resp.status_code == 404


def test_restore_drafts_rejects_unknown_plan_id(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    resp = api.post("/plans/not-a-real-plan-id/restore-drafts", headers=headers)
    assert resp.status_code == 404


# --- B07.4: audit_events -----------------------------------------------------


_ALLOWED_AUDIT_METADATA_KEYS = {
    "draft_id",
    "scenario_id",
    "scenario_kind",
    "plan_id",
    "previous_plan_id",
    "reason",
}


def _assert_audit_metadata_is_allowlisted_and_bounded(rows):
    for row in rows:
        assert isinstance(row["metadata"], dict)
        for key, value in row["metadata"].items():
            assert key in _ALLOWED_AUDIT_METADATA_KEYS
            assert isinstance(value, str)
            assert len(value) <= 64


def test_audit_events_written_for_draft_confirm_replay_conflict_and_restore(tmp_path):
    api = client(tmp_path)
    demo, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    scenario = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()

    draft = api.post(
        "/plans/drafts", headers=headers, json=plan_draft_body(scenario, profile)
    ).json()
    confirm_headers = headers | {"Idempotency-Key": "audit-req-1"}
    first_confirm = api.post(f"/plans/{draft['draft_id']}/confirm", headers=confirm_headers)
    assert first_confirm.status_code == 200
    # replay (same key, same draft)
    replay = api.post(f"/plans/{draft['draft_id']}/confirm", headers=confirm_headers)
    assert replay.status_code == 200

    # conflict: same key, a *different* draft
    other_scenario = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    other_profile = api.get("/profile", headers=headers).json()
    other_draft = api.post(
        "/plans/drafts", headers=headers, json=plan_draft_body(other_scenario, other_profile)
    ).json()
    conflict_resp = api.post(f"/plans/{other_draft['draft_id']}/confirm", headers=confirm_headers)
    assert conflict_resp.status_code == 409

    plan_id = first_confirm.json()["plan_id"]
    restore = api.post(f"/plans/{plan_id}/restore-drafts", headers=headers)
    assert restore.status_code == 200

    rows = audit_rows(tmp_path, demo["session_id"])
    event_types = {row["event_type"] for row in rows}
    assert "plan.draft_created" in event_types
    assert "plan.confirmed" in event_types
    assert "plan.confirm_replayed" in event_types
    assert "plan.confirm_rejected" in event_types
    assert "plan.restore_draft_created" in event_types
    # Never log raw finance input, transcripts, tokens/keys or PII -- only
    # short ids/reason strings from a fixed allowlist (AGENTS.md).
    _assert_audit_metadata_is_allowlisted_and_bounded(rows)


def test_audit_event_written_for_rejected_plan_draft_creation(tmp_path):
    api = client(tmp_path)
    demo, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    scenario = api.post("/tools/simulate-purchase", headers=headers, json=purchase()).json()
    resp = api.post(
        "/plans/drafts",
        headers=headers,
        json=plan_draft_body(scenario, profile, base_version=profile["version"] + 1),
    )
    assert resp.status_code == 409
    rows = audit_rows(tmp_path, demo["session_id"])
    assert any(row["event_type"] == "plan.draft_rejected" for row in rows)
    _assert_audit_metadata_is_allowlisted_and_bounded(rows)


def test_audit_event_written_for_rejected_restore(tmp_path):
    api = client(tmp_path)
    demo, headers = session(api)
    resp = api.post("/plans/not-a-real-plan-id/restore-drafts", headers=headers)
    assert resp.status_code == 404
    rows = audit_rows(tmp_path, demo["session_id"])
    assert any(row["event_type"] == "plan.restore_rejected" for row in rows)


def test_audit_event_written_for_profile_confirm_conflict(tmp_path):
    api = client(tmp_path)
    demo, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    draft_a = api.post(
        "/profile/drafts", headers=headers, json=profile_draft_body(profile, balance_vnd=1_000_000)
    ).json()
    api.post(
        f"/profile/drafts/{draft_a['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "profile-conflict-key"},
    )
    profile2 = api.get("/profile", headers=headers).json()
    draft_b = api.post(
        "/profile/drafts", headers=headers, json=profile_draft_body(profile2, balance_vnd=2_000_000)
    ).json()
    # Same idempotency key as draft_a's confirm, but a different draft_id.
    resp = api.post(
        f"/profile/drafts/{draft_b['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "profile-conflict-key"},
    )
    assert resp.status_code == 409
    rows = audit_rows(tmp_path, demo["session_id"])
    assert any(row["event_type"] == "profile.confirm_rejected" for row in rows)


# --- IL01/v0.3: POST /tools/query-metric ------------------------------------


def test_query_metric_matches_hand_verified_fixture(tmp_path):
    """Same hand-computed numbers as tests/test_semantic.py's
    test_actual_expense_total_and_category_filter_match_hand_computation and
    test_compare_period_reports_both_values_and_an_integer_delta, proven
    here through the HTTP route (session/bearer-derived) instead of calling
    query_metric() directly."""
    api = client(tmp_path)
    _, headers = session(api)

    net = api.post(
        "/tools/query-metric",
        headers=headers,
        json={"metric": "net_cashflow", "period": "2026-11-01:2026-12-31"},
    )
    assert net.status_code == 200
    net_body = net.json()
    assert net_body["value"] == 0
    assert net_body["unit"] == "vnd"
    assert net_body["period_start"] == "2026-11-01"
    assert net_body["period_end"] == "2026-12-31"
    assert net_body["filters"] == {}
    assert net_body["compare_period"] is None
    assert "snapshot_id" in net_body
    assert net_body["metric_version"] == "v1"

    category = api.post(
        "/tools/query-metric",
        headers=headers,
        json={
            "metric": "actual_expense",
            "filters": {"category": "pre-salary essentials"},
            "period": "2026-11-01:2026-12-31",
        },
    ).json()
    assert category["value"] == 8_000_000

    compared = api.post(
        "/tools/query-metric",
        headers=headers,
        json={
            "metric": "net_cashflow",
            "period": "2026-12-01:2026-12-31",
            "compare": "current_month",
        },
    ).json()
    assert compared["value"] == 8_000_000
    assert compared["compare_period"] == "current_month"
    assert compared["compare_value"] == -8_000_000
    assert compared["delta"] == 16_000_000


def test_query_metric_exposes_versioned_v2_cash_outflow_and_zero_income_rule(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)

    legacy = api.post(
        "/tools/query-metric",
        headers=headers,
        json={
            "metric": "savings_rate",
            "source": "ledger",
            "period": "2026-11-01:2026-11-30",
        },
    )
    versioned = api.post(
        "/tools/query-metric",
        headers=headers,
        json={
            "metric": "savings_rate",
            "source": "ledger",
            "metric_version": "v2",
            "period": "2026-11-01:2026-11-30",
            "compare": "previous_month",
        },
    )
    cash_outflow = api.post(
        "/tools/query-metric",
        headers=headers,
        json={
            "metric": "cash_outflow",
            "source": "ledger",
            "metric_version": "v2",
            "period": "2026-10-01:2026-10-31",
        },
    )

    assert legacy.status_code == versioned.status_code == cash_outflow.status_code == 200
    assert legacy.json()["metric_version"] == "v1"
    assert legacy.json()["value"] == 0.0
    assert versioned.json()["metric_version"] == "v2"
    assert versioned.json()["value"] is None
    assert versioned.json()["compare_value"] == pytest.approx(0.1)
    assert versioned.json()["delta"] is None
    assert cash_outflow.json()["metric_version"] == "v2"
    assert cash_outflow.json()["value"] == 18_000_000


def test_query_metric_rejects_unknown_metric_category_and_malformed_period(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)

    unknown_metric = api.post(
        "/tools/query-metric",
        headers=headers,
        json={"metric": "not_a_real_metric", "period": "2026-11-01:2026-12-31"},
    )
    assert unknown_metric.status_code == 422

    unknown_category = api.post(
        "/tools/query-metric",
        headers=headers,
        json={
            "metric": "actual_expense",
            "filters": {"category": "free text injection"},
            "period": "2026-11-01:2026-12-31",
        },
    )
    assert unknown_category.status_code == 422

    disallowed_filter = api.post(
        "/tools/query-metric",
        headers=headers,
        json={"metric": "net_cashflow", "filters": {"category": "salary"}, "period": "current_month"},
    )
    assert disallowed_filter.status_code == 422

    malformed_period = api.post(
        "/tools/query-metric",
        headers=headers,
        json={"metric": "net_cashflow", "period": "not_a_period"},
    )
    assert malformed_period.status_code == 422

    # None of the rejected calls should ever reach a 500 or return a value.
    for resp in (unknown_metric, unknown_category, disallowed_filter, malformed_period):
        assert resp.status_code == 422
        assert "detail" in resp.json()


def test_query_metric_requires_bearer(tmp_path):
    api = client(tmp_path)
    body = {"metric": "net_cashflow", "period": "current_month"}
    assert api.post("/tools/query-metric", json=body).status_code == 401
    bad_headers = {"Authorization": "Bearer not-a-real-token"}
    assert api.post("/tools/query-metric", headers=bad_headers, json=body).status_code == 401


# --- IL02/v0.3: POST /tools/forecast-cashflow -------------------------------


def test_forecast_cashflow_series_band_contains_median_and_rejects_past_horizon(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    resp = api.post(
        "/tools/forecast-cashflow", headers=headers, json={"horizon_date": "2027-05-01"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["basis"] == "synthetic"
    assert body["as_of"] == "2026-11-28"
    assert body["horizon_date"] == "2027-05-01"
    assert "snapshot_id" in body
    assert len(body["series"]) > 1
    for point in body["series"]:
        assert point["p10_vnd"] <= point["median_vnd"] <= point["p90_vnd"]
    # First point is as_of itself -- zero time elapsed, zero band width.
    assert body["series"][0]["p10_vnd"] == body["series"][0]["median_vnd"] == body["series"][0]["p90_vnd"]

    past = api.post(
        "/tools/forecast-cashflow", headers=headers, json={"horizon_date": "2000-01-01"}
    )
    assert past.status_code == 422


def test_forecast_cashflow_requires_bearer(tmp_path):
    api = client(tmp_path)
    body = {"horizon_date": "2026-11-30"}
    assert api.post("/tools/forecast-cashflow", json=body).status_code == 401
    bad_headers = {"Authorization": "Bearer not-a-real-token"}
    assert api.post("/tools/forecast-cashflow", headers=bad_headers, json=body).status_code == 401


# --- IL01/IL02 session isolation --------------------------------------------


def test_query_metric_and_forecast_cashflow_are_session_isolated(tmp_path):
    """Neither route accepts a session_id in its body -- both derive it only
    from the bearer (current_session()). Proven by editing only session 1's
    cashflow items (removing them entirely) and checking session 2's own
    query-metric/forecast-cashflow results still reflect its own, untouched
    snapshot -- never session 1's edit."""
    api = client(tmp_path)
    _, first = session(api)
    _, second = session(api)

    profile = api.get("/profile", headers=first).json()
    draft = api.post(
        "/profile/drafts", headers=first, json=profile_draft_body(profile, items=[])
    ).json()
    api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=first | {"Idempotency-Key": "metric-forecast-iso"},
    )

    metric_body = {"metric": "net_cashflow", "period": "current_month"}
    first_metric = api.post("/tools/query-metric", headers=first, json=metric_body).json()
    second_metric = api.post("/tools/query-metric", headers=second, json=metric_body).json()
    assert first_metric["snapshot_id"] != second_metric["snapshot_id"]
    assert first_metric["value"] == 0  # session 1's items were removed
    assert second_metric["value"] == -8_000_000  # untouched demo fixture (test_semantic.py)

    forecast_body = {"horizon_date": "2026-11-30"}
    first_forecast = api.post("/tools/forecast-cashflow", headers=first, json=forecast_body).json()
    second_forecast = api.post("/tools/forecast-cashflow", headers=second, json=forecast_body).json()
    assert first_forecast["snapshot_id"] != second_forecast["snapshot_id"]
    # No declared items left for session 1 -> zero synthetic uncertainty
    # band at every point (forecasting.py's _daily_shock_vnd is 0.0 when
    # snapshot.items is empty) -- p10 == median == p90 everywhere.
    assert first_forecast["series"][-1]["p10_vnd"] == first_forecast["series"][-1]["median_vnd"]
    # Session 2's own items are untouched, so by the same horizon its band
    # has already widened past zero.
    assert second_forecast["series"][-1]["p10_vnd"] < second_forecast["series"][-1]["median_vnd"]


# --- IL04/L5.2: confirmed preference wired into POST /tools/optimize-goals -


def test_optimize_goals_route_matches_direct_call_with_no_hint_for_fresh_session(tmp_path):
    """IL04 wiring: the route now calls fetch_draft_history()/
    compute_priority_preference() internally, but a session with no optimize-style
    draft history yet must produce byte-identical output to calling
    optimizer.optimize_goals() directly with no hint at all -- empty
    priority_hint ({}) takes the same `not priority_hint` branch as None in
    optimizer._apply_priority_hint, so this is not merely an equivalent
    result, it is the same code path. This session has created zero drafts
    of any kind, so fetch_draft_history() returns [] and
    compute_priority_preference([]) returns an empty hint and a cold-start
    explanation."""
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    horizon = "2027-11-28"  # the demo fixture goal's own deadline (seed.py)

    route_response = api.post(
        "/tools/optimize-goals", headers=headers, json={"horizon_date": horizon}
    ).json()
    route_result = route_response["result"]
    preference = route_response["preference"]
    assert preference == route_response["assumptions"]["preference"]
    assert set(preference) == {
        "version",
        "signal_source",
        "confirmed_signal_count",
        "priority_hint",
        "explanation",
        "explanations",
    }
    assert preference["version"] == "confirmed_plan_choices_v1"
    assert preference["signal_source"] == "confirmed_plan_receipts"
    assert preference["confirmed_signal_count"] == 0
    assert preference["priority_hint"] == {}
    assert "0 distinct confirmed plan receipt" in preference["explanation"]

    # Independently rebuild the same Snapshot/GoalSpec objects
    # `_finance_snapshot()`/the route build internally, from the same
    # profile data, and call the pure function directly with no hint.
    items = tuple(
        CashItem(
            date.fromisoformat(it["due_date"]),
            it["amount_vnd"] if it["kind"] == "income" else -it["amount_vnd"],
            it["label"],
            it.get("recurrence", "none"),
        )
        for it in profile["items"]
    )
    snapshot = Snapshot(
        profile["snapshot_id"],
        date.fromisoformat(profile["as_of"]),
        profile["balance_vnd"],
        profile["reserve_vnd"],
        items,
    )
    goal_specs = [
        GoalSpec(
            goal_id=g["id"],
            name=g["name"],
            target_vnd=g["target_vnd"],
            funded_vnd=g["funded_vnd"],
            deadline=date.fromisoformat(g["deadline"]),
            priority=g["priority"],
            hard_deadline=g["hard_deadline"],
        )
        for g in profile["goals"]
    ]
    direct_result = optimize_goals(snapshot, goal_specs, date.fromisoformat(horizon))

    assert route_result == direct_result


def test_optimize_goals_preference_is_receipt_backed_deduped_and_keeps_hard_deadline(
    tmp_path,
):
    api = client(tmp_path)
    data, headers = session(api)
    initial_profile = api.get("/profile", headers=headers).json()
    setup = api.post(
        "/profile/drafts",
        headers=headers,
        json=profile_draft_body(
            initial_profile,
            balance_vnd=50_000_000,
            reserve_vnd=10_000_000,
            items=[],
            goals=[
                {
                    "name": "Hard deadline goal",
                    "target_vnd": 10_000_000,
                    "funded_vnd": 0,
                    "deadline": "2027-01-01",
                    "priority": 1,
                    "hard_deadline": True,
                },
                {
                    "name": "Soft goal A",
                    "target_vnd": 30_000_000,
                    "funded_vnd": 0,
                    "deadline": "2027-11-28",
                    "priority": 3,
                    "hard_deadline": False,
                },
                {
                    "name": "Soft goal B",
                    "target_vnd": 30_000_000,
                    "funded_vnd": 0,
                    "deadline": "2027-11-28",
                    "priority": 3,
                    "hard_deadline": False,
                },
            ],
        ),
    )
    assert setup.status_code == 200
    api.post(
        f"/profile/drafts/{setup.json()['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "preference-hard-goals-profile"},
    )
    profile = api.get("/profile", headers=headers).json()
    hard_goal_id = next(goal["id"] for goal in profile["goals"] if goal["hard_deadline"])
    horizon = "2027-11-28"

    cold_start = api.post(
        "/tools/optimize-goals", headers=headers, json={"horizon_date": horizon}
    ).json()
    cold_hard_allocation = cold_start["result"]["allocation"][hard_goal_id]
    plan_draft = api.post(
        "/plans/drafts",
        headers=headers,
        json=plan_draft_body(cold_start, profile),
    )
    assert plan_draft.status_code == 200
    confirm_headers = headers | {"Idempotency-Key": "preference-plan-confirm"}
    first_receipt = api.post(
        f"/plans/{plan_draft.json()['draft_id']}/confirm", headers=confirm_headers
    )
    replay_receipt = api.post(
        f"/plans/{plan_draft.json()['draft_id']}/confirm", headers=confirm_headers
    )
    assert first_receipt.status_code == replay_receipt.status_code == 200
    assert replay_receipt.json() == first_receipt.json()

    # Give the active ledger an unmistakable reserve breach and request the
    # optional forecast gate together with the learned preference.
    _set_ledger_monthly_totals(
        tmp_path, data["session_id"], [0] * 12, [100_000_000] * 12
    )
    confirmed = api.post(
        "/tools/optimize-goals",
        headers=headers,
        json={"horizon_date": horizon, "forecast_month_start": "2026-12-01"},
    ).json()
    preference = confirmed["preference"]
    assert preference == confirmed["assumptions"]["preference"]
    assert preference["confirmed_signal_count"] == 1
    assert preference["signal_source"] == "confirmed_plan_receipts"
    assert preference["priority_hint"]
    assert "1 distinct confirmed plan receipt" in preference["explanation"]
    assert confirmed["result"]["forecast_risk_checked"] is True
    assert confirmed["result"]["forecast_stress_breach"] is True
    assert confirmed["result"]["feasible"] is False
    assert all("transcript" not in key.lower() for key in preference)
    assert confirmed["result"]["allocation"][hard_goal_id] == cold_hard_allocation
    assert hard_goal_id not in {
        item["goal_id"] for item in confirmed["result"]["unmet_goals"]
    }

    # A committed-looking plan without a matching receipt is not a signal.
    with create_engine(_db_url(tmp_path)).begin() as connection:
        receipt = connection.execute(
            select(idempotency.c.receipt_json).where(
                idempotency.c.session_id == data["session_id"],
                idempotency.c.request_key == "preference-plan-confirm",
            )
        ).scalar_one()
        connection.execute(
            update(idempotency)
            .where(
                idempotency.c.session_id == data["session_id"],
                idempotency.c.request_key == "preference-plan-confirm",
            )
            .values(receipt_json={**receipt, "version": receipt["version"] + 1})
        )
    invalid_receipt = api.post(
        "/tools/optimize-goals", headers=headers, json={"horizon_date": horizon}
    ).json()
    assert invalid_receipt["preference"]["confirmed_signal_count"] == 0
    assert invalid_receipt["preference"]["priority_hint"] == {}
    assert invalid_receipt["result"] == cold_start["result"]


def test_optimize_goals_unaffected_by_unrelated_profile_draft_history(tmp_path):
    """A regression check at the fixture already hand-verified in
    test_optimize_goals_returns_scenario_and_matches_hand_verified_allocation:
    that test's own session has one kind='profile' draft (the setup draft
    establishing the custom goal) in its history by construction, which
    compute_priority_preference() must still produce an empty hint (a
    'profile'-kind draft
    carries no payment_type/allocation shape, see
    personalization._classify()) -- so the allocation must match exactly
    the same hand-verified number as before this slice's change."""
    api = client(tmp_path)
    _, headers = session(api)
    profile = api.get("/profile", headers=headers).json()
    draft = api.post(
        "/profile/drafts", headers=headers, json=_single_goal_profile_draft(profile)
    ).json()
    api.post(
        f"/profile/drafts/{draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "optimize-goals-il04-setup"},
    )
    goal_id = api.get("/profile", headers=headers).json()["goals"][0]["id"]

    resp = api.post(
        "/tools/optimize-goals", headers=headers, json={"horizon_date": "2027-01-01"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["feasible"] is True
    assert body["result"]["allocation"] == {goal_id: 30_000_000}
    assert body["result"]["unmet_goals"] == []


# --- L6.1b: `forecast_month_start` wiring into `/tools/optimize-goals` -----


def test_optimize_goals_route_without_forecast_month_start_matches_pre_l61b_behavior(tmp_path):
    """L6.1b additive field proof: omitting `forecast_month_start` (the
    default) and explicitly sending it as `null` must both reproduce the
    exact route output from before this field existed -- the same
    `optimizer.optimize_goals()` call with `forecast_risk=None`, same
    discipline as
    `test_optimize_goals_route_matches_direct_call_with_no_hint_for_fresh_session`'s
    own direct-call comparison, applied to this specific new field."""
    api = client(tmp_path)
    _, headers = session(api)
    horizon = "2027-11-28"  # the demo fixture goal's own deadline (seed.py)

    omitted = api.post(
        "/tools/optimize-goals", headers=headers, json={"horizon_date": horizon}
    ).json()
    explicit_null = api.post(
        "/tools/optimize-goals",
        headers=headers,
        json={"horizon_date": horizon, "forecast_month_start": None},
    ).json()

    assert omitted["result"] == explicit_null["result"]
    assert "forecast_risk_checked" not in omitted["result"]
    assert "forecast_month_start" not in omitted["assumptions"]
    assert "forecast_month_start" not in explicit_null["assumptions"]


def test_optimize_goals_forecast_gate_fires_through_route_on_stress_breach(tmp_path):
    """The gate must actually fire end to end through the HTTP route, not
    just in `optimizer.py`'s own unit tests: a baseline (declared-cashflow)
    allocation that is feasible gets forced to `feasible: False` once the
    ledger-derived forecast for the nearest eligible future month shows a
    reserve-floor breach, with the pre-gate value preserved under
    `baseline_feasible` and the transparency fields documented in
    docs/api-contract.md's L6.1b section all present.

    Round 3 resolution: `forecast_month_start` must now equal the first
    full calendar month strictly after the session's `as_of` (here,
    "2026-12-01" for a session created "today", 2026-11-29) -- not
    `forecast_ledger()`'s own `forecast_month` (round 2's requirement,
    which deadlocked against `compare_monthly_forecast_risk()`'s own
    future-month rule; see docs/api-contract.md's L6.1b section). The
    ledger's median-of-last-3-complete-months figures are applied to that
    eligible month as a typical-month magnitude, not a month-specific
    prediction."""
    api = client(tmp_path)
    data, headers = session(api)
    # Deterministically force forecast_ledger()'s median-of-last-3-months
    # baseline to predict a catastrophic expense -- the planned/declared
    # cashflow (what the baseline check above uses) is untouched.
    incomes = [20_000_000] * 12
    expenses = [18_000_000] * 9 + [500_000_000] * 3
    _set_ledger_monthly_totals(tmp_path, data["session_id"], incomes, expenses)

    resp = api.post(
        "/tools/optimize-goals",
        headers=headers,
        json={"horizon_date": "2027-11-28", "forecast_month_start": "2026-12-01"},
    )
    assert resp.status_code == 200
    body = resp.json()
    result = body["result"]
    assert result["baseline_feasible"] is True
    assert result["feasible"] is False
    assert result["forecast_risk_checked"] is True
    assert result["forecast_stress_breach"] is True
    assert result["forecast_basis_calibrated"] is False
    assert result["forecast_risk_source"] == "synthetic_ledger"
    assert result["forecast_risk_basis"] == "synthetic"
    assert result["forecast_risk_seed_version"] == "demo-ledger-v2"
    assert result["forecast_month_start"] == "2026-12-01"
    assert body["assumptions"]["forecast_month_start"] == "2026-12-01"


def test_optimize_goals_forecast_gate_does_not_fire_without_stress_breach(tmp_path):
    """Same wiring, but the ledger-derived forecast for the eligible month
    does not breach the reserve floor: `forecast_risk_checked` is still
    reported (the gate ran), but `feasible` is left exactly as the baseline
    computed it -- no downgrade when there is nothing to downgrade for."""
    api = client(tmp_path)
    data, headers = session(api)
    incomes = [20_000_000] * 12
    expenses = [5_000_000] * 12
    _set_ledger_monthly_totals(tmp_path, data["session_id"], incomes, expenses)

    resp = api.post(
        "/tools/optimize-goals",
        headers=headers,
        json={"horizon_date": "2027-11-28", "forecast_month_start": "2026-12-01"},
    )
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["forecast_risk_checked"] is True
    assert result["forecast_stress_breach"] is False
    assert result["baseline_feasible"] is True
    assert result["feasible"] is True


def test_optimize_goals_forecast_month_start_with_insufficient_ledger_history_returns_422(
    tmp_path,
):
    """Backend/data UX decision for `ledger_forecast.InsufficientLedgerHistoryError`
    (recorded in docs/api-contract.md's L6.1b section): the route returns 422
    rather than silently skipping the gate, because `forecast_month_start` is
    an explicit request to risk-check a month and a result that cannot
    actually be risk-checked must never be reported as `feasible` anyway."""
    api = client(tmp_path)
    data, headers = session(api)
    _shrink_ledger_history(tmp_path, data["session_id"], date(2026, 8, 1))

    resp = api.post(
        "/tools/optimize-goals",
        headers=headers,
        json={"horizon_date": "2027-11-28", "forecast_month_start": "2026-12-01"},
    )
    assert resp.status_code == 422


def test_optimize_goals_forecast_month_start_mismatch_returns_422(tmp_path):
    """Round 3 resolution: the route now requires `forecast_month_start` to
    equal the nearest eligible future month (the first full calendar month
    strictly after the session's `as_of` -- "2026-12-01" for a session
    created "today", 2026-11-29), not `forecast_ledger()`'s own
    `forecast_month` (round 2's requirement, which deadlocked -- see
    docs/api-contract.md's L6.1b section). A caller naming any other month,
    including the old round-2 "predicted month" framing ("2026-11-01"),
    must get a distinct 422 naming the correct eligible month, not a
    silently relabeled result that claims a risk check for a month whose
    numbers were never actually computed for it (AGENTS.md: never let a
    result claim more than was verified)."""
    api = client(tmp_path)
    data, headers = session(api)
    incomes = [20_000_000] * 12
    expenses = [5_000_000] * 12
    _set_ledger_monthly_totals(tmp_path, data["session_id"], incomes, expenses)

    resp = api.post(
        "/tools/optimize-goals",
        headers=headers,
        json={"horizon_date": "2027-11-28", "forecast_month_start": "2026-11-01"},
    )
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert "2026-12" in detail
    assert "insufficient" not in detail.lower()


def test_optimize_goals_forecast_gate_is_session_isolated(tmp_path):
    """A stress-forcing ledger mutation on one session must never affect a
    second session's own optimize-goals result, whether or not the second
    call even opts into the forecast gate."""
    api = client(tmp_path)
    stressed, stressed_headers = session(api)
    _safe, safe_headers = session(api)

    incomes = [20_000_000] * 12
    expenses = [18_000_000] * 9 + [500_000_000] * 3
    _set_ledger_monthly_totals(tmp_path, stressed["session_id"], incomes, expenses)

    stressed_resp = api.post(
        "/tools/optimize-goals",
        headers=stressed_headers,
        json={"horizon_date": "2027-11-28", "forecast_month_start": "2026-12-01"},
    ).json()
    safe_resp = api.post(
        "/tools/optimize-goals", headers=safe_headers, json={"horizon_date": "2027-11-28"}
    ).json()

    assert stressed_resp["result"]["feasible"] is False
    assert stressed_resp["result"]["forecast_stress_breach"] is True
    assert "forecast_risk_checked" not in safe_resp["result"]
    assert safe_resp["result"]["feasible"] is True
