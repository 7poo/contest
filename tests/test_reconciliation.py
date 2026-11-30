"""Structured daily reconciliation staging and confirmed actual overlay."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.db_schema import (
    demo_datasets,
    financial_snapshots,
    ledger_reconciliation_entries,
    scenarios,
    sessions,
)
from fintwin.repository import ScenarioMismatch, get_scenario, get_scenarios_for_comparison
from sqlalchemy import create_engine, func, select


def _setup(tmp_path, *, name="reconciliation.db", ledger_variant="classic", count=1):
    url = f"sqlite+pysqlite:///{tmp_path / name}"
    api = TestClient(create_app(url))
    sessions_and_headers = []
    for _ in range(count):
        session = api.post("/demo/session", json={"ledger_variant": ledger_variant}).json()
        sessions_and_headers.append(
            (session, {"Authorization": f"Bearer {session['token']}"})
        )
    return url, api, sessions_and_headers


def _entry(entry_id=None, *, direction="expense", amount_vnd=12_345, category="food"):
    return {
        "entry_id": entry_id or str(uuid4()),
        "direction": direction,
        "amount_vnd": amount_vnd,
        "category": category,
    }


def _draft_body(api, headers, entries):
    profile = api.get("/profile", headers=headers).json()
    history = api.get("/ledger/history", headers=headers).json()
    return (
        {
            "base_snapshot_id": profile["snapshot_id"],
            "base_version": profile["version"],
            "transaction_date": history["dataset"]["history_end"],
            "entries": entries,
        },
        profile,
        history["dataset"],
    )


def _metric(api, headers, metric, transaction_date):
    response = api.post(
        "/tools/query-metric",
        headers=headers,
        json={
            "metric": metric,
            "source": "ledger",
            "period": f"{transaction_date}:{transaction_date}",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["value"]


def test_reconciliation_preview_is_uncommitted_and_confirm_updates_actuals_once(tmp_path):
    url, api, [(session, headers)] = _setup(tmp_path)
    entries = [
        _entry(direction="income", amount_vnd=70_000, category="salary"),
        _entry(direction="expense", amount_vnd=12_345, category="food"),
    ]
    body, profile, seed_manifest = _draft_body(api, headers, entries)
    income_before = _metric(api, headers, "total_income", body["transaction_date"])
    expense_before = _metric(api, headers, "actual_expense", body["transaction_date"])

    response = api.post("/ledger/reconciliation/drafts", headers=headers, json=body)
    assert response.status_code == 200, response.text
    draft = response.json()
    assert set(draft) == {
        "draft_id",
        "status",
        "base_snapshot_id",
        "base_version",
        "preview",
    }
    preview = draft["preview"]
    assert preview["planned"] is None
    assert preview["variance"] is None
    assert preview["actual"] == {
        "income_vnd": income_before,
        "expense_vnd": expense_before,
        "net_vnd": income_before - expense_before,
    }
    assert preview["projected_actual"] == {
        "income_vnd": income_before + 70_000,
        "expense_vnd": expense_before + 12_345,
        "net_vnd": income_before + 70_000 - expense_before - 12_345,
    }

    engine = create_engine(url)
    with engine.connect() as connection:
        count_before = connection.execute(
            select(func.count()).select_from(ledger_reconciliation_entries).where(
                ledger_reconciliation_entries.c.session_id == session["session_id"]
            )
        ).scalar_one()
    assert count_before == 0

    confirmation_headers = headers | {"Idempotency-Key": "recon-confirm-1"}
    first = api.post(
        f"/ledger/reconciliation/drafts/{draft['draft_id']}/confirm",
        headers=confirmation_headers,
    )
    replay = api.post(
        f"/ledger/reconciliation/drafts/{draft['draft_id']}/confirm",
        headers=confirmation_headers,
    )
    assert first.status_code == 200, first.text
    assert replay.status_code == 200
    assert replay.json() == first.json()
    receipt = first.json()
    assert receipt["status"] == "committed"
    assert receipt["version"] == profile["version"] + 1
    assert receipt["transaction_count"] == 2
    assert len(receipt["transaction_ids"]) == 2

    current_profile = api.get("/profile", headers=headers).json()
    assert current_profile["snapshot_id"] == profile["snapshot_id"]
    assert current_profile["balance_vnd"] == profile["balance_vnd"]
    assert current_profile["version"] == receipt["version"]
    assert _metric(api, headers, "total_income", body["transaction_date"]) == income_before + 70_000
    assert (
        _metric(api, headers, "actual_expense", body["transaction_date"])
        == expense_before + 12_345
    )

    with engine.connect() as connection:
        stored_count = connection.execute(
            select(func.count()).select_from(ledger_reconciliation_entries).where(
                ledger_reconciliation_entries.c.session_id == session["session_id"]
            )
        ).scalar_one()
        manifest = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == session["session_id"])
        ).mappings().one()
    assert stored_count == 2
    assert manifest["transaction_count"] == seed_manifest["transaction_count"]
    assert manifest["opening_balance_vnd"] == seed_manifest["opening_balance_vnd"]
    engine.dispose()


def test_reconciliation_duplicate_and_stale_pending_drafts_are_rejected(tmp_path):
    _, api, [(_, headers)] = _setup(tmp_path)
    reused_id = str(uuid4())
    body, _, _ = _draft_body(api, headers, [_entry(reused_id)])
    duplicate_rows = {**body, "entries": [_entry(reused_id), _entry(reused_id)]}
    assert api.post("/ledger/reconciliation/drafts", headers=headers, json=duplicate_rows).status_code == 422

    first_preview = api.post("/ledger/reconciliation/drafts", headers=headers, json=body)
    second_preview = api.post("/ledger/reconciliation/drafts", headers=headers, json=body)
    assert first_preview.status_code == second_preview.status_code == 200
    first_draft, second_draft = first_preview.json(), second_preview.json()

    first_commit = api.post(
        f"/ledger/reconciliation/drafts/{first_draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "recon-first"},
    )
    assert first_commit.status_code == 200, first_commit.text
    stale_commit = api.post(
        f"/ledger/reconciliation/drafts/{second_draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "recon-second"},
    )
    assert stale_commit.status_code == 409

    refreshed_body, _, _ = _draft_body(api, headers, [_entry(reused_id)])
    duplicate_commit = api.post(
        "/ledger/reconciliation/drafts", headers=headers, json=refreshed_body
    )
    assert duplicate_commit.status_code == 409


def test_parallel_reconciliation_confirm_with_same_key_returns_one_receipt(tmp_path):
    _, api, [(_, headers)] = _setup(tmp_path, name="parallel-recon.db")
    body, _, _ = _draft_body(api, headers, [_entry(), _entry(direction="income", category="salary")])
    draft_response = api.post("/ledger/reconciliation/drafts", headers=headers, json=body)
    assert draft_response.status_code == 200, draft_response.text
    draft_id = draft_response.json()["draft_id"]
    barrier = Barrier(2)

    def confirm_once():
        barrier.wait()
        return api.post(
            f"/ledger/reconciliation/drafts/{draft_id}/confirm",
            headers=headers | {"Idempotency-Key": "parallel-recon"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: confirm_once(), range(2)))
    assert [result.status_code for result in results] == [200, 200]
    assert results[0].json() == results[1].json()

    current_profile = api.get("/profile", headers=headers).json()
    assert current_profile["version"] == body["base_version"] + 1


def test_reconciliation_requires_session_scope_and_history_window(tmp_path):
    _, api, [(_, first_headers), (_, second_headers)] = _setup(
        tmp_path, name="recon-scope.db", count=2
    )
    body, _, dataset = _draft_body(api, first_headers, [_entry()])
    outside_date = date.fromisoformat(dataset["history_start"]) - timedelta(days=1)
    outside = {**body, "transaction_date": outside_date.isoformat()}
    assert api.post("/ledger/reconciliation/drafts", headers=first_headers, json=outside).status_code == 422

    draft = api.post("/ledger/reconciliation/drafts", headers=first_headers, json=body).json()
    foreign_confirm = api.post(
        f"/ledger/reconciliation/drafts/{draft['draft_id']}/confirm",
        headers=second_headers | {"Idempotency-Key": "foreign-recon"},
    )
    assert foreign_confirm.status_code == 404


def test_reconciliation_version_bump_stales_existing_plan_and_reopens_workflow(tmp_path):
    _, api, [(_, headers)] = _setup(tmp_path, name="recon-stale-plan.db")
    profile = api.get("/profile", headers=headers).json()
    scenario_response = api.post(
        "/tools/simulate-purchase",
        headers=headers,
        json={
            "amount_vnd": 25_000_000,
            "payment_type": "cash",
            "purchase_date": "2026-11-28",
            "horizon_date": "2026-11-30",
        },
    )
    assert scenario_response.status_code == 200, scenario_response.text
    plan_draft = api.post(
        "/plans/drafts",
        headers=headers,
        json={
            "scenario_id": scenario_response.json()["scenario_id"],
            "base_snapshot_id": profile["snapshot_id"],
            "base_version": profile["version"],
            "note": "",
        },
    )
    assert plan_draft.status_code == 200, plan_draft.text

    old_workflow_response = api.post(
        "/agent/turns",
        headers=headers,
        json={
            "input_text": "Lập kế hoạch tài chính của tôi",
            "snapshot_id": profile["snapshot_id"],
        },
    )
    assert old_workflow_response.status_code == 200, old_workflow_response.text
    old_workflow = old_workflow_response.json()

    body, _, _ = _draft_body(api, headers, [_entry()])
    recon_draft = api.post(
        "/ledger/reconciliation/drafts", headers=headers, json=body
    ).json()
    committed = api.post(
        f"/ledger/reconciliation/drafts/{recon_draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "recon-stales-planning"},
    )
    assert committed.status_code == 200, committed.text
    assert committed.json()["version"] == profile["version"] + 1

    stale_plan = api.post(
        f"/plans/{plan_draft.json()['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "plan-after-reconcile"},
    )
    assert stale_plan.status_code == 409

    current_profile = api.get("/profile", headers=headers).json()
    assert current_profile["snapshot_id"] == profile["snapshot_id"]
    assert current_profile["version"] == profile["version"] + 1
    new_workflow_response = api.post(
        "/agent/turns",
        headers=headers,
        json={
            "input_text": "Lập kế hoạch tài chính của tôi",
            "snapshot_id": current_profile["snapshot_id"],
        },
    )
    assert new_workflow_response.status_code == 200, new_workflow_response.text
    new_workflow = new_workflow_response.json()
    assert new_workflow["workflow_id"] != old_workflow["workflow_id"]

    stale_turn = api.post(
        "/agent/turns",
        headers=headers,
        json={
            "input_text": "Ưu tiên mục tiêu Emergency fund, đến ngày 2027-10-01",
            "snapshot_id": current_profile["snapshot_id"],
            "workflow_id": old_workflow["workflow_id"],
            "workflow_revision": old_workflow["workflow_revision"],
        },
    )
    assert stale_turn.status_code == 409


def test_bill_eligible_expenses_are_scoped_and_ordered(tmp_path):
    _, api, [(session, headers)] = _setup(
        tmp_path, name="bill-eligible.db", ledger_variant="expanded"
    )
    response = api.get("/bills/eligible-expenses", headers=headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["snapshot_id"] == session["snapshot_id"]
    assert payload["version"] == 1
    assert len(payload["expenses"]) <= 100
    expected = sorted(payload["expenses"], key=lambda row: row["transaction_id"])
    expected = sorted(expected, key=lambda row: row["transaction_date"], reverse=True)
    assert payload["expenses"] == expected


def test_classic_session_has_no_bill_eligible_expenses_route(tmp_path):
    _, api, [(_, headers)] = _setup(tmp_path, name="bill-eligible-classic.db")
    response = api.get("/bills/eligible-expenses", headers=headers)
    assert response.status_code == 422


def test_legacy_scenario_uses_immutable_snapshot_version_as_fallback(tmp_path):
    url, api, [(session, headers)] = _setup(tmp_path, name="legacy-scenario.db")
    profile = api.get("/profile", headers=headers).json()
    profile_draft = api.post(
        "/profile/drafts",
        headers=headers,
        json={
            "balance_vnd": profile["balance_vnd"],
            "reserve_vnd": profile["reserve_vnd"],
            "as_of": profile["as_of"],
            "items": profile["items"],
            "goals": profile["goals"],
            "base_snapshot_id": profile["snapshot_id"],
            "base_version": profile["version"],
        },
    ).json()
    updated = api.post(
        f"/profile/drafts/{profile_draft['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "legacy-scenario-profile"},
    )
    assert updated.status_code == 200, updated.text
    profile_v2 = api.get("/profile", headers=headers).json()
    assert profile_v2["version"] == 2

    scenario_id = str(uuid4())
    engine = create_engine(url)
    with engine.begin() as connection:
        immutable_version = connection.execute(
            select(financial_snapshots.c.version).where(
                financial_snapshots.c.session_id == session["session_id"],
                financial_snapshots.c.id == profile_v2["snapshot_id"],
            )
        ).scalar_one()
        connection.execute(
            scenarios.insert().values(
                id=scenario_id,
                session_id=session["session_id"],
                snapshot_id=profile_v2["snapshot_id"],
                kind="purchase",
                assumptions_json={"horizon_date": "2027-11-28"},
                result_json={},
            )
        )
    assert immutable_version == 2

    with engine.connect() as connection:
        scenario = get_scenario(
            connection, session_id=session["session_id"], scenario_id=scenario_id
        )
        comparable = get_scenarios_for_comparison(
            connection,
            session_id=session["session_id"],
            scenario_ids=[scenario_id],
            horizon_date="2027-11-28",
        )
    assert scenario.base_version == immutable_version
    assert comparable[0].base_version == immutable_version

    with engine.begin() as connection:
        connection.execute(
            sessions.update()
            .where(sessions.c.id == session["session_id"])
            .values(version=immutable_version + 1)
        )
    with engine.connect() as connection:
        stale = get_scenario(
            connection, session_id=session["session_id"], scenario_id=scenario_id
        )
        assert stale.base_version == immutable_version
        try:
            get_scenarios_for_comparison(
                connection,
                session_id=session["session_id"],
                scenario_ids=[scenario_id],
                horizon_date="2027-11-28",
            )
        except ScenarioMismatch:
            pass
        else:
            raise AssertionError("legacy scenario must not inherit a later session version")
    engine.dispose()

