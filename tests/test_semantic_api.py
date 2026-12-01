import os
from datetime import date

import fintwin.app as app_module
import pytest
from fastapi.testclient import TestClient
from fintwin.semantic.query import SemanticQuery


@pytest.fixture
def semantic_session(tmp_path):
    with TestClient(app_module.create_app(f"sqlite+pysqlite:///{tmp_path / 'semantic.db'}")) as api:
        session = api.post("/demo/session", json={"profile_id": "standard"}).json()
        headers = {"Authorization": f"Bearer {session['token']}"}
        profile = api.get("/profile", headers=headers).json()
        yield api, headers, profile["snapshot_id"]


def _october_count():
    return {
        "operation": "count", "start_date": "2026-10-01", "end_date": "2026-10-31",
    }


def test_semantic_routes_scope_reads_and_answer_chat(semantic_session, monkeypatch):
    api, headers, snapshot_id = semantic_session
    history = api.get("/ledger/history", headers=headers).json()["transactions"]
    expected = sum(row["transaction_date"].startswith("2026-10-") for row in history)
    assert expected == 122
    assert api.get("/tools/semantic-catalog").status_code == 401
    assert api.get("/tools/semantic-catalog", headers=headers).status_code == 200

    body = {"snapshot_id": snapshot_id, "query": _october_count()}
    assert api.post("/tools/semantic-query", json=body).status_code == 401
    assert api.post("/tools/semantic-query", headers=headers, json=body).json()["count"] == expected
    grouped = body | {"query": _october_count() | {"group_by": "month"}}
    response = api.post("/tools/semantic-query", headers=headers, json=grouped)
    assert response.status_code == 200
    assert response.json()["groups"] == [{"key": "2026-10", "count": expected}]
    other_session = api.post("/demo/session", json={"profile_id": "tight_budget"}).json()
    other_headers = {"Authorization": f"Bearer {other_session['token']}"}
    assert api.post("/tools/semantic-query", headers=other_headers, json=body).status_code == 409
    forbidden_plan = body | {"query": _october_count() | {"session_id": other_session["session_id"]}}
    assert api.post("/tools/semantic-query", headers=headers, json=forbidden_plan).status_code == 422

    def planner(question, *, as_of):
        assert question == "Tháng 10/2026 có bao nhiêu giao dịch?"
        assert isinstance(as_of, date)
        return SemanticQuery.model_validate(_october_count())

    monkeypatch.setattr(app_module, "plan_semantic_question", planner)
    turn = api.post(
        "/agent/turns", headers=headers,
        json={"snapshot_id": snapshot_id, "input_text": "Tra cứu: Tháng 10/2026 có bao nhiêu giao dịch?"},
    )
    assert turn.status_code == 200
    assert f"Có {expected} giao dịch" in turn.json()["assistant_text"]
    assert turn.json()["events"] == []


def test_semantic_ask_rejects_stale_snapshot_before_model(semantic_session, monkeypatch):
    api, headers, _ = semantic_session

    def planner(*args, **kwargs):
        pytest.fail("the provider must not be invoked for a stale snapshot")

    monkeypatch.setattr(app_module, "plan_semantic_question", planner)
    response = api.post(
        "/tools/semantic-ask", headers=headers,
        json={"snapshot_id": "other-snapshot", "question": "Đếm giao dịch tháng 10/2026"},
    )
    assert response.status_code == 409


def test_semantic_ask_rejects_snapshot_changed_during_planning(semantic_session, monkeypatch):
    api, headers, snapshot_id = semantic_session
    profile = api.get("/profile", headers=headers).json()
    draft_body = {key: profile[key] for key in ("as_of", "balance_vnd", "reserve_vnd", "items", "goals")}
    draft_body.update(base_snapshot_id=snapshot_id, base_version=profile["version"])
    draft = api.post("/profile/drafts", headers=headers, json=draft_body)
    assert draft.status_code == 200

    def planner(question, *, as_of):
        draft_id = draft.json()["draft_id"]
        receipt = api.post(
            f"/profile/drafts/{draft_id}/confirm",
            headers=headers | {"Idempotency-Key": "semantic-race-test"},
        )
        assert receipt.status_code == 200
        return SemanticQuery.model_validate(_october_count())

    monkeypatch.setattr(app_module, "plan_semantic_question", planner)
    response = api.post(
        "/tools/semantic-ask", headers=headers,
        json={"snapshot_id": snapshot_id, "question": "Đếm giao dịch tháng 10/2026"},
    )
    assert response.status_code == 409


def test_semantic_api_filters_canonical_transaction_type(semantic_session, monkeypatch):
    api, _, _ = semantic_session
    created = api.post("/demo/session", json={"profile_id": "standard", "ledger_variant": "expanded"})
    assert created.status_code == 200
    headers = {"Authorization": f"Bearer {created.json()['token']}"}
    snapshot_id = api.get("/profile", headers=headers).json()["snapshot_id"]
    history = api.get("/ledger/history", headers=headers).json()["transactions"]
    matches = [
        row for row in history
        if row["transaction_date"].startswith("2026-10-") and row["transaction_type"] == "expense"
    ]
    assert matches and any(row["transaction_type"] == "internal_transfer" for row in history)
    query = _october_count() | {"transaction_type": "expense"}
    response = api.post(
        "/tools/semantic-query", headers=headers, json={"snapshot_id": snapshot_id, "query": query},
    )
    assert response.status_code == 200
    assert response.json()["count"] == len(matches)

    monkeypatch.setattr(app_module, "plan_semantic_question", lambda *args, **kwargs: SemanticQuery(**query))
    response = api.post(
        "/agent/turns", headers=headers,
        json={"snapshot_id": snapshot_id, "input_text": "Tra cứu: Có bao nhiêu khoản chi tiêu tháng 10/2026?"},
    )
    assert response.status_code == 200
    assert f"Có {len(matches)} giao dịch" in response.json()["assistant_text"]
    assert "loại chi tiêu" in response.json()["assistant_text"]


@pytest.mark.skipif(not os.getenv("FINTWIN_POSTGRES_URL"), reason="PostgreSQL test URL not configured")
def test_semantic_queries_on_postgres():
    with TestClient(app_module.create_app(os.environ["FINTWIN_POSTGRES_URL"])) as api:
        session = api.post("/demo/session", json={"profile_id": "standard"}).json()
        headers = {"Authorization": f"Bearer {session['token']}"}
        snapshot_id = api.get("/profile", headers=headers).json()["snapshot_id"]
        history = api.get("/ledger/history", headers=headers).json()["transactions"]
        matches = [
            row for row in history
            if row["transaction_date"].startswith("2026-10-") and row["category"] == "food"
            and row["direction"] == "expense"
        ]
        assert len(matches) > 2
        query = _october_count() | {"group_by": "month", "category": "food", "direction": "expense"}
        response = api.post(
            "/tools/semantic-query", headers=headers, json={"snapshot_id": snapshot_id, "query": query},
        )
        assert response.status_code == 200
        assert response.json()["groups"] == [{"key": "2026-10", "count": len(matches)}]

        query = _october_count() | {"operation": "list", "limit": 2, "category": "food", "direction": "expense"}
        response = api.post(
            "/tools/semantic-query", headers=headers, json={"snapshot_id": snapshot_id, "query": query},
        )
        assert response.status_code == 200
        rows = response.json()["transactions"]
        assert len(rows) == 2
        assert [row["date"] for row in rows] == sorted(
            (row["transaction_date"] for row in matches), reverse=True,
        )[:2]


@pytest.mark.skipif(os.getenv("FINTWIN_TEST_DEEPSEEK_LIVE") != "1", reason="opt-in provider smoke")
@pytest.mark.parametrize(
    ("question", "operation", "field"),
    [
        ("Tháng 10/2026 có bao nhiêu giao dịch?", "count", "count"),
        ("Đếm số giao dịch thuộc loại hoàn tiền trong tháng 10/2026.", "count", "count"),
        ("Liệt kê 3 giao dịch chi ăn uống từ 1 đến 31 tháng 10 năm 2026.", "list", "transactions"),
        ("Tổng chi tiêu thực tế tháng 10/2026 là bao nhiêu?", "metric", "value"),
        ("Đọc dự báo thu chi giả lập tháng kế tiếp theo baseline hiện có.", "forecast", "forecast_month"),
    ],
)
def test_semantic_deepseek_live(semantic_session, question, operation, field):
    api, headers, snapshot_id = semantic_session
    answer = api.post(
        "/tools/semantic-ask", headers=headers, json={"snapshot_id": snapshot_id, "question": question},
    )
    assert answer.status_code == 200, answer.json().get("detail")
    plan = answer.json()["query"]
    result = answer.json()["result"]
    assert plan["operation"] == operation
    if operation != "forecast":
        assert (plan["start_date"], plan["end_date"]) == ("2026-10-01", "2026-10-31")
    if operation == "list":
        assert plan["limit"] == 3
        assert len(result[field]) == 3
        assert {row["category"] for row in result[field]} == {"food"}
        assert {row["direction"] for row in result[field]} == {"expense"}
    if operation == "metric":
        assert plan["metric"] == "actual_expense"
        assert result[field] == 18_000_000
    if operation == "count":
        history = api.get("/ledger/history", headers=headers).json()["transactions"]
        if "hoàn tiền" in question:
            assert plan["transaction_type"] == "refund"
            assert result[field] == 0  # The classic demo fixture has no refund movements.
        else:
            assert result[field] == sum(row["transaction_date"].startswith("2026-10-") for row in history)
    if operation == "forecast":
        baseline = api.post("/tools/forecast-ledger", headers=headers, json={}).json()
        assert result[field] == baseline[field]
        assert result["predicted_expense_vnd"] == baseline["predicted_expense_vnd"]
