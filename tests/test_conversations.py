"""A conversation owns short-term balance, transcript, and advice context."""

import json
from datetime import date
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from fintwin.agent.llm_client import LlmUnavailable
from fintwin.app import create_app
from fintwin.db_schema import drafts, scenarios
from fintwin.finance import _add_months
from sqlalchemy import create_engine, func, select


class FriendlyModel:
    def __init__(self):
        self.inputs = []

    def complete_json(self, *, system, user):
        self.inputs.append(json.loads(user))
        if len(self.inputs) == 1:
            return {"needs_finance_tools": False, "reply": "Chào bạn, hôm nay thế nào?"}
        return {"needs_finance_tools": False, "reply": "Mình nghe đây. Việc nào cần ưu tiên trước?"}


class UnavailableModel:
    def complete_json(self, *, system, user):
        raise LlmUnavailable("network")


def test_delete_conversation_requires_owner_and_removes_transcript_not_profile(tmp_path):
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'delete.db'}"))
    owner = api.post("/demo/session").json()
    other = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {owner['token']}"}
    other_headers = {"Authorization": f"Bearer {other['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat_id = api.post("/conversations", headers=headers).json()["id"]
    body = {"input_text": "hello", "snapshot_id": owner["snapshot_id"], "request_id": str(uuid4())}
    assert api.post(f"/conversations/{chat_id}/turns", headers=headers, json=body).status_code == 200
    assert api.delete(f"/conversations/{chat_id}", headers=other_headers).status_code == 404
    assert len(api.get(f"/conversations/{chat_id}", headers=headers).json()["messages"]) == 2
    assert api.delete(f"/conversations/{chat_id}", headers=headers).status_code == 204
    assert api.get(f"/conversations/{chat_id}", headers=headers).status_code == 404
    assert api.post(f"/conversations/{chat_id}/turns", headers=headers, json=body).status_code == 404
    assert api.get("/conversations", headers=headers).json()["conversations"] == []
    assert api.get("/profile", headers=headers).json() == profile


def test_conversation_turn_replays_without_duplicate_messages(tmp_path):
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'replay.db'}"))
    session = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    chat_id = api.post("/conversations", headers=headers).json()["id"]
    body = {"input_text": "hello", "snapshot_id": session["snapshot_id"], "request_id": str(uuid4())}

    first = api.post(f"/conversations/{chat_id}/turns", headers=headers, json=body)
    replay = api.post(f"/conversations/{chat_id}/turns", headers=headers, json=body)

    assert first.status_code == replay.status_code == 200
    assert replay.json() == first.json()
    messages = api.get(f"/conversations/{chat_id}", headers=headers).json()["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]


def test_stated_balance_with_savings_and_investment_gets_a_plan(tmp_path):
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'budget.db'}"))
    session = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat_id = api.post("/conversations", headers=headers).json()["id"]

    response = api.post(f"/conversations/{chat_id}/turns", headers=headers, json={
        "input_text": "tôi có 30tr thì bạn thử lên 1 kế hoạch đầu tư, tiết kiệm, chi phí sinh hoạt đi",
        "snapshot_id": profile["snapshot_id"],
    })

    assert response.status_code == 200
    turn = response.json()
    text = turn["assistant_text"].casefold()
    assert "30.000.000 đồng" in text
    assert all(cue in text for cue in ("chi phí sinh hoạt", "dự phòng", "tiết kiệm", "đầu tư"))
    assert "bạn muốn bắt đầu từ đâu" not in text
    assert turn["events"] == []
    assert api.get("/profile", headers=headers).json() == profile


def test_social_chat_uses_model_and_recent_memory_without_making_up_finances(tmp_path):
    model = FriendlyModel()
    api = TestClient(create_app(
        f"sqlite+pysqlite:///{tmp_path / 'social.db'}", conversation_client=model,
    ))
    session = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat_id = api.post("/conversations", headers=headers).json()["id"]

    def turn(text):
        response = api.post(f"/conversations/{chat_id}/turns", headers=headers, json={
            "input_text": text, "snapshot_id": profile["snapshot_id"],
        })
        assert response.status_code == 200, response.text
        return response.json()["assistant_text"]

    assert turn("hello") == "Chào bạn, hôm nay thế nào?"
    assert turn("Hôm nay công việc hơi mệt") == "Mình nghe đây. Việc nào cần ưu tiên trước?"
    assert model.inputs[1]["history"][0]["text"] == "hello"
    assert model.inputs[1]["history"][1]["role"] == "assistant"
    before = len(model.inputs)
    assert "5,000,000 VND" in turn("Tôi có 5 tr")
    assert len(model.inputs) == before


def test_social_greeting_stays_human_when_model_is_unavailable(tmp_path):
    api = TestClient(create_app(
        f"sqlite+pysqlite:///{tmp_path / 'fallback.db'}", conversation_client=UnavailableModel(),
    ))
    session = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat_id = api.post("/conversations", headers=headers).json()["id"]
    response = api.post(f"/conversations/{chat_id}/turns", headers=headers, json={
        "input_text": "hello", "snapshot_id": profile["snapshot_id"],
    })
    assert response.status_code == 200
    assert response.json()["assistant_text"] == "Chào bạn! Mình đây. Hôm nay bạn muốn trao đổi chuyện gì?"


def test_conversation_persists_and_new_chat_has_clean_context(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'conversations.db'}"
    api = TestClient(create_app(url))
    session = api.post("/demo/session", json={"profile_id": "steady_salary"}).json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat_id = api.post("/conversations", headers=headers).json()["id"]

    def turn(text):
        response = api.post(
            f"/conversations/{chat_id}/turns", headers=headers,
            json={"input_text": text, "snapshot_id": profile["snapshot_id"]},
        )
        assert response.status_code == 200, response.text
        return response.json()["assistant_text"]

    balance = turn("Tôi có 5 tr lên kế hoạch mua điện thoại")
    assert "5,000,000" in balance and "giá điện thoại" in balance
    assert "phí 0 VND" not in balance
    phone = turn("Tôi muốn mua điện thoại")
    assert "5,000,000" in phone and "giá" in phone
    advice = turn("Máy giá 7 tr")
    assert "7,000,000" in advice and "mua ngay" in advice
    assert "5,000,000" in advice
    terms = turn("Thế trả góp?")
    assert "phí" in terms and "tham khảo" in terms
    first_due = _add_months(date.fromisoformat(profile["as_of"]), 1).isoformat()
    installment = turn(f"Trả góp 6 tháng, phí 300000 VND, kỳ đầu {first_due}")
    assert "300,000 VND" in installment and "mỗi kỳ" in installment.lower()
    assert "chưa lưu kế hoạch" in installment
    explanation = turn("Vì sao?")
    assert "sàn" in explanation and "phí" in explanation

    reopened = TestClient(create_app(url))
    saved = reopened.get(f"/conversations/{chat_id}", headers=headers)
    assert saved.status_code == 200
    assert [item["role"] for item in saved.json()["messages"]] == ["user", "assistant"] * 6
    assert saved.json()["messages"][0]["text"] == "Tôi có 5 tr lên kế hoạch mua điện thoại"
    listed = reopened.get("/conversations", headers=headers).json()["conversations"]
    assert listed[0]["title"].startswith("Tôi có 5 tr")

    fresh = reopened.post("/conversations", headers=headers).json()
    assert fresh["messages"] == [] and fresh["id"] != chat_id
    other = reopened.post(
        f"/conversations/{fresh['id']}/turns", headers=headers,
        json={"input_text": "Tôi muốn mua điện thoại", "snapshot_id": profile["snapshot_id"]},
    ).json()["assistant_text"]
    assert f"{profile['balance_vnd']:,}" in other
    assert api.get("/profile", headers=headers).json()["balance_vnd"] == profile["balance_vnd"]

    engine = create_engine(url)
    with engine.connect() as connection:
        for table in (drafts, scenarios):
            assert connection.execute(
                select(func.count()).select_from(table).where(table.c.session_id == session["session_id"])
            ).scalar_one() == 0


def test_conversation_is_owned_by_session(tmp_path):
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'ownership.db'}"))
    first = api.post("/demo/session").json()
    second = api.post("/demo/session").json()
    first_headers = {"Authorization": f"Bearer {first['token']}"}
    second_headers = {"Authorization": f"Bearer {second['token']}"}
    chat_id = api.post("/conversations", headers=first_headers).json()["id"]
    profile = api.get("/profile", headers=second_headers).json()
    assert api.get(f"/conversations/{chat_id}", headers=second_headers).status_code == 404
    assert api.post(
        f"/conversations/{chat_id}/turns", headers=second_headers,
        json={"input_text": "Xin chào", "snapshot_id": profile["snapshot_id"]},
    ).status_code == 404


@pytest.mark.parametrize("question", [
    "Lập một kế hoạch tài chính trả góp xe máy vision35 tr",
    "Lập kế hoạch tài chính trả góp xe máy vision35 tr",
])
def test_bike_purchase_plan_understands_price_and_preserves_context(tmp_path, question):
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'bike.db'}", intent_interpreter=None))
    session = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat_id = api.post("/conversations", headers=headers).json()["id"]

    def turn(text):
        response = api.post(f"/conversations/{chat_id}/turns", headers=headers, json={
            "input_text": text, "snapshot_id": profile["snapshot_id"], "request_id": str(uuid4()),
        })
        assert response.status_code == 200, response.text
        return response.json()

    first = turn(question)
    assert first["workflow"] is None
    assert "35.000.000" in first["assistant_text"]
    assert "trả góp" in first["assistant_text"].casefold()
    assert "tháng" in first["assistant_text"].casefold()
    assert first["events"] == []
    second = turn("12 tháng")
    assert "phí" in second["assistant_text"].casefold()
    assert second["events"] == []
    assert api.get("/profile", headers=headers).json() == profile