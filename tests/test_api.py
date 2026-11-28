"""Route-level tests for the PostgreSQL-schema-backed API (B04).

Runs against a SQLite file via the same SQLAlchemy table definitions in
`db_schema.py` -- fast and Docker-free, proving routing/validation/ownership
logic. It is deliberately NOT treated as proof of PostgreSQL locking/
transaction semantics; that proof is `tests/test_db.py` and
`tests/test_postgres_schema.py` against a real PostgreSQL container. See
`HANDOFF.md`'s B04 entry for why this split is deliberate.
"""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.db_schema import sessions as sessions_table
from sqlalchemy import create_engine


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
    plan_draft = api.post("/plans/drafts", headers=headers, json=purchase()).json()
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
    draft = api.post("/plans/drafts", headers=headers, json=purchase()).json()
    assert draft["status"] == "pending"
    assert api.get("/plans", headers=headers).json()["plans"] == []  # missing-click case

    confirm_headers = headers | {"Idempotency-Key": "request-1"}
    first = api.post(f"/plans/{draft['draft_id']}/confirm", headers=confirm_headers)
    second = api.post(f"/plans/{draft['draft_id']}/confirm", headers=confirm_headers)
    assert first.status_code == second.status_code == 200
    assert first.json()["plan_id"] == second.json()["plan_id"]
    assert len(api.get("/plans", headers=headers).json()["plans"]) == 1

    stale = api.post("/plans/drafts", headers=headers, json=purchase()).json()
    profile = api.get("/profile", headers=headers).json()
    mover = api.post(
        "/profile/drafts",
        headers=headers,
        json=profile_draft_body(profile, reserve_vnd=20_000_000),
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
    draft = api.post("/plans/drafts", headers=headers, json=purchase()).json()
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
    draft = api.post("/plans/drafts", headers=first, json=purchase()).json()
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
