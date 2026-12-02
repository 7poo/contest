"""Editing the profile context follows draft -> explicit confirm -> idempotent transaction -> receipt."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.db_schema import (
    audit_events,
    profile_assets,
    profile_context_drafts,
    profile_debts,
    sessions,
)
from sqlalchemy import create_engine, func, select, update

NEW_DEBT = {
    "kind": "personal_loan",
    "label": "Vay mua xe",
    "balance_vnd": 40_000_000,
    "monthly_payment_vnd": 2_000_000,
    "annual_rate_bp": 1_800,
    "remaining_months": 20,
    "next_due_date": "2026-12-15",
    "recorded_in_ledger_category": None,
}


@pytest.fixture
def app_env(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'context-edit.db'}"
    api = TestClient(create_app(url))

    def open_session(profile_id="standard"):
        created = api.post("/demo/session", json={"profile_id": profile_id}).json()
        headers = {"Authorization": f"Bearer {created['token']}"}
        profile = api.get("/profile", headers=headers).json()
        return created["session_id"], headers, profile

    return api, url, open_session


def _draft(api, headers, profile, **sections):
    return api.post(
        "/profile/context/drafts",
        headers=headers,
        json={"base_snapshot_id": profile["snapshot_id"], "base_version": profile["version"], **sections},
    )


def _confirm(api, headers, draft_id, key="key-1"):
    return api.post(
        f"/profile/context/drafts/{draft_id}/confirm", headers={**headers, "Idempotency-Key": key}
    )


def _session_row(url, session_id):
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return connection.execute(select(sessions).where(sessions.c.id == session_id)).one()
    finally:
        engine.dispose()


def _count(url, table, session_id):
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return connection.execute(
                select(func.count()).select_from(table).where(table.c.session_id == session_id)
            ).scalar_one()
    finally:
        engine.dispose()


def test_a_draft_previews_the_effect_and_writes_nothing(app_env):
    api, url, open_session = app_env
    session_id, headers, profile = open_session("standard")
    before = api.get("/profile/context", headers=headers).json()
    assert not before["debts"]

    response = _draft(api, headers, profile, debts=[NEW_DEBT])

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "pending" and body["sections_replaced"] == ["debts"]
    preview = body["preview"]
    assert preview["assessment_before"]["total_debt_vnd"] == 0
    assert preview["assessment_after"]["total_debt_vnd"] == 40_000_000
    assert preview["assessment_after"]["monthly_debt_payment_vnd"] == 2_000_000
    assert {"code": "high_interest_debt", "severity": "high"} not in preview["assessment_before"]["risks"]
    assert preview["sections"]["debts"][0]["label"] == "Vay mua xe"
    assert api.get("/profile/context", headers=headers).json() == before
    assert _session_row(url, session_id).version == profile["version"]
    assert _count(url, profile_debts, session_id) == 0
    assert session_id not in response.text


def test_confirm_replaces_only_the_named_sections_and_bumps_the_version(app_env):
    api, url, open_session = app_env
    session_id, headers, profile = open_session("steady_salary")
    before = api.get("/profile/context", headers=headers).json()
    drafted = _draft(
        api,
        headers,
        profile,
        debts=[NEW_DEBT],
        risk_preference="growth",
        household={
            "adults_with_income": 2,
            "dependent_children": 2,
            "dependent_parents": 0,
            "living_arrangement": "with_partner",
            "income_type": "salary",
            "income_stability": "stable",
            "income_sources": 2,
        },
    ).json()

    receipt = _confirm(api, headers, drafted["draft_id"])

    assert receipt.status_code == 200, receipt.text
    receipt_body = receipt.json()
    assert receipt_body["status"] == "committed"
    assert receipt_body["version"] == profile["version"] + 1
    assert sorted(receipt_body["sections_replaced"]) == ["debts", "household", "risk_preference"]
    after = api.get("/profile/context", headers=headers).json()
    assert [debt["label"] for debt in after["debts"]] == ["Vay mua xe"]
    assert after["household"]["dependent_children"] == 2
    assert after["risk_preference"] == "growth"
    for kept in ("assets", "insurance", "annual_obligations", "life_events"):
        assert after[kept] == before[kept]
    assert after["assessment"]["total_debt_vnd"] == 40_000_000
    assert api.get("/profile", headers=headers).json()["snapshot_id"] == profile["snapshot_id"]
    assert api.get("/profile", headers=headers).json()["version"] == profile["version"] + 1
    assert _session_row(url, session_id).current_snapshot_id == profile["snapshot_id"]


def test_an_empty_list_clears_a_section(app_env):
    api, url, open_session = app_env
    session_id, headers, profile = open_session("steady_salary")
    assert _count(url, profile_assets, session_id) > 0

    drafted = _draft(api, headers, profile, assets=[]).json()
    assert _confirm(api, headers, drafted["draft_id"]).status_code == 200

    assert api.get("/profile/context", headers=headers).json()["assets"] == []
    assert _count(url, profile_assets, session_id) == 0


def test_the_agent_answers_from_the_confirmed_context(app_env):
    api, _, open_session = app_env
    _, headers, profile = open_session("standard")
    asked = {"input_text": "Tôi còn nợ bao nhiêu?", "snapshot_id": profile["snapshot_id"]}
    assert "không ghi khoản nợ" in api.post("/agent/turns", headers=headers, json=asked).json()["assistant_text"]

    drafted = _draft(api, headers, profile, debts=[NEW_DEBT]).json()
    _confirm(api, headers, drafted["draft_id"])

    fresh = api.get("/profile", headers=headers).json()
    text = api.post(
        "/agent/turns", headers=headers, json={**asked, "snapshot_id": fresh["snapshot_id"]}
    ).json()["assistant_text"]
    assert "Vay mua xe" in text and "40.000.000 đồng" in text


def test_replaying_the_same_key_returns_the_same_receipt_without_a_second_write(app_env):
    api, url, open_session = app_env
    session_id, headers, profile = open_session("standard")
    drafted = _draft(api, headers, profile, debts=[NEW_DEBT]).json()

    first = _confirm(api, headers, drafted["draft_id"], key="same-key")
    replay = _confirm(api, headers, drafted["draft_id"], key="same-key")

    assert first.status_code == replay.status_code == 200
    assert first.json() == replay.json()
    assert _session_row(url, session_id).version == profile["version"] + 1
    assert _count(url, profile_debts, session_id) == 1


def test_a_key_reused_for_another_draft_is_a_conflict(app_env):
    api, _, open_session = app_env
    _, headers, profile = open_session("standard")
    first = _draft(api, headers, profile, debts=[NEW_DEBT]).json()
    second = _draft(api, headers, profile, risk_preference="growth").json()
    assert _confirm(api, headers, first["draft_id"], key="shared").status_code == 200

    assert _confirm(api, headers, second["draft_id"], key="shared").status_code == 409


def test_confirm_requires_an_idempotency_key(app_env):
    api, _, open_session = app_env
    _, headers, profile = open_session("standard")
    drafted = _draft(api, headers, profile, debts=[NEW_DEBT]).json()

    missing = api.post(f"/profile/context/drafts/{drafted['draft_id']}/confirm", headers=headers)

    assert missing.status_code == 400


def test_a_second_draft_from_the_same_base_is_stale_after_the_first_is_confirmed(app_env):
    api, url, open_session = app_env
    session_id, headers, profile = open_session("standard")
    first = _draft(api, headers, profile, debts=[NEW_DEBT]).json()
    second = _draft(api, headers, profile, risk_preference="growth").json()
    assert _confirm(api, headers, first["draft_id"], key="a").status_code == 200

    stale = _confirm(api, headers, second["draft_id"], key="b")

    assert stale.status_code == 409
    assert api.get("/profile/context", headers=headers).json()["risk_preference"] != "growth"
    engine = create_engine(url)
    with engine.connect() as connection:
        reasons = [
            row.metadata_json.get("reason")
            for row in connection.execute(
                select(audit_events).where(
                    audit_events.c.session_id == session_id,
                    audit_events.c.event_type == "profile_context.confirm_rejected",
                )
            )
        ]
    engine.dispose()
    assert reasons == ["stale_snapshot"]


def test_a_draft_is_stale_once_the_profile_version_moves_and_new_drafts_need_the_new_base(app_env):
    api, url, open_session = app_env
    session_id, headers, profile = open_session("standard")
    drafted = _draft(api, headers, profile, debts=[NEW_DEBT]).json()
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            update(sessions).where(sessions.c.id == session_id).values(version=sessions.c.version + 1)
        )
    engine.dispose()

    assert _confirm(api, headers, drafted["draft_id"]).status_code == 409
    assert _draft(api, headers, profile, debts=[NEW_DEBT]).status_code == 409
    assert _count(url, profile_debts, session_id) == 0


def test_an_expired_draft_cannot_be_confirmed(app_env):
    api, url, open_session = app_env
    session_id, headers, profile = open_session("standard")
    drafted = _draft(api, headers, profile, debts=[NEW_DEBT]).json()
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            update(profile_context_drafts)
            .where(profile_context_drafts.c.id == drafted["draft_id"])
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
    engine.dispose()

    assert _confirm(api, headers, drafted["draft_id"]).status_code == 409
    assert _count(url, profile_debts, session_id) == 0


def test_another_session_cannot_confirm_the_draft(app_env):
    api, url, open_session = app_env
    owner_id, owner_headers, owner_profile = open_session("standard")
    _, other_headers, _ = open_session("standard")
    drafted = _draft(api, owner_headers, owner_profile, debts=[NEW_DEBT]).json()

    assert _confirm(api, other_headers, drafted["draft_id"]).status_code == 404
    assert _count(url, profile_debts, owner_id) == 0


def test_the_audit_event_for_a_confirmation_holds_no_amounts_or_labels(app_env):
    api, url, open_session = app_env
    session_id, headers, profile = open_session("standard")
    drafted = _draft(api, headers, profile, debts=[NEW_DEBT]).json()
    _confirm(api, headers, drafted["draft_id"])

    engine = create_engine(url)
    with engine.connect() as connection:
        events = connection.execute(
            select(audit_events).where(
                audit_events.c.session_id == session_id,
                audit_events.c.event_type == "profile_context.confirmed",
            )
        ).all()
    engine.dispose()
    assert len(events) == 1
    assert set(events[0].metadata_json) == {"draft_id"}
    assert "Vay mua xe" not in str(events[0]._mapping) and "40000000" not in str(events[0]._mapping)


@pytest.mark.parametrize(
    "sections",
    [
        {},
        {"debts": [{**NEW_DEBT, "kind": "casino"}]},
        {"debts": [{**NEW_DEBT, "balance_vnd": -1}]},
        {"debts": [{**NEW_DEBT, "balance_vnd": 1_000_000, "monthly_payment_vnd": 2_000_000}]},
        {"debts": [{**NEW_DEBT, "annual_rate_bp": 10_001}]},
        {"debts": [{**NEW_DEBT, "recorded_in_ledger_category": "gambling"}]},
        {"debts": [{**NEW_DEBT, "label": "bad\nlabel"}]},
        {"debts": [{**NEW_DEBT, "label": ""}]},
        {"debts": [{**NEW_DEBT, "balance_vnd": 40_000_000.5}]},
        {"debts": [{**NEW_DEBT, "session_id": "other"}]},
        {"debts": [NEW_DEBT] * 11},
        {"debts": [{**NEW_DEBT, "next_due_date": "2099-01-01"}]},
        {"risk_preference": "yolo"},
        {"insurance": [{"kind": "health", "label": "BHYT", "annual_premium_vnd": -5}]},
        {"annual_obligations": [{"label": "Học phí", "amount_vnd": 1, "due_month": 13, "essential": True}]},
        {"life_events": [{"kind": "other", "label": "x", "target_date": "2027-01-01", "estimated_cost_vnd": 0}]},
        {"household": {"adults_with_income": 1}},
        {"unknown_section": []},
        {"session_id": "someone-else", "risk_preference": "growth"},
    ],
)
def test_untrusted_input_is_rejected_at_the_boundary(app_env, sections):
    api, url, open_session = app_env
    session_id, headers, profile = open_session("standard")

    response = _draft(api, headers, profile, **sections)

    assert response.status_code == 422, response.text
    engine = create_engine(url)
    with engine.connect() as connection:
        assert connection.execute(
            select(func.count()).select_from(profile_context_drafts)
        ).scalar_one() == 0
    engine.dispose()
    assert _session_row(url, session_id).version == profile["version"]


def test_draft_requires_the_bearer(app_env):
    api, _, open_session = app_env
    _, _, profile = open_session("standard")

    response = api.post(
        "/profile/context/drafts",
        json={"base_snapshot_id": profile["snapshot_id"], "base_version": profile["version"],
              "risk_preference": "growth"},
    )

    assert response.status_code == 401
