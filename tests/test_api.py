from fastapi.testclient import TestClient
from fintwin.app import create_app


def client(tmp_path):
    return TestClient(create_app(tmp_path / "test.db"))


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


def test_health_and_isolation(tmp_path):
    api = client(tmp_path)
    assert api.get("/health").json() == {"status": "ok"}
    _, first = session(api)
    _, second = session(api)
    assert api.get("/profile").status_code == 401
    assert api.get("/profile", headers=first).json()["snapshot"]["balance_vnd"] == 35_000_000
    api.patch("/profile", headers=first, json={"balance_vnd": 10_000_000})
    assert api.get("/profile", headers=second).json()["snapshot"]["balance_vnd"] == 35_000_000


def test_draft_confirm_once_and_stale_version(tmp_path):
    api = client(tmp_path)
    _, headers = session(api)
    draft = api.post("/plans/drafts", headers=headers, json=purchase()).json()
    assert draft["status"] == "pending"
    assert api.get("/plans", headers=headers).json()["plans"] == []
    confirm_headers = headers | {"Idempotency-Key": "request-1"}
    first = api.post(f"/plans/{draft['draft_id']}/confirm", headers=confirm_headers)
    second = api.post(f"/plans/{draft['draft_id']}/confirm", headers=confirm_headers)
    assert first.status_code == second.status_code == 200
    assert first.json()["plan_id"] == second.json()["plan_id"]
    assert len(api.get("/plans", headers=headers).json()["plans"]) == 1
    stale = api.post("/plans/drafts", headers=headers, json=purchase()).json()
    api.patch("/profile", headers=headers, json={"reserve_vnd": 20_000_000})
    assert (
        api.post(
            f"/plans/{stale['draft_id']}/confirm",
            headers=headers | {"Idempotency-Key": "request-2"},
        ).status_code
        == 409
    )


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
