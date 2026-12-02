"""Saved conversations use the typed agent gateway and keep scoped context."""

import io
import json
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from threading import Event
from uuid import uuid4

import fintwin.app as app_module
import pytest
from fastapi.testclient import TestClient
from fintwin.agent.llm_client import LlmUnavailable
from fintwin.app import create_app
from fintwin.voice_routes import PCM_MIME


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


class FixedReplyModel:
    def __init__(self, reply):
        self.reply = reply

    def complete_json(self, *, system, user):
        return {"needs_finance_tools": False, "reply": self.reply}


class BlockingModel:
    def __init__(self):
        self.entered = Event()
        self.release = Event()

    def complete_json(self, *, system, user):
        self.entered.set()
        assert self.release.wait(5)
        return {"needs_finance_tools": False, "reply": "Mình nghe đây. Bạn muốn kể thêm không?"}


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


def test_saved_conversation_rejects_overlapping_turn_and_keeps_sequence_valid(tmp_path):
    model = BlockingModel()
    api = TestClient(create_app(
        f"sqlite+pysqlite:///{tmp_path / 'overlap.db'}", conversation_client=model,
    ))
    session = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat_id = api.post("/conversations", headers=headers).json()["id"]

    def first_turn():
        return api.post(f"/conversations/{chat_id}/turns", headers=headers, json={
            "input_text": "hello", "snapshot_id": profile["snapshot_id"], "request_id": str(uuid4()),
        })

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(first_turn)
        assert model.entered.wait(5)
        overlap = api.post(f"/conversations/{chat_id}/turns", headers=headers, json={
            "input_text": "Hôm nay mình hơi mệt", "snapshot_id": profile["snapshot_id"],
            "request_id": str(uuid4()),
        })
        assert overlap.status_code == 409
        assert overlap.json()["detail"] == "agent turn is still processing; retry with the same request_id"
        model.release.set()
        assert first.result(timeout=5).status_code == 200

    messages = api.get(f"/conversations/{chat_id}", headers=headers).json()["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]


def test_stated_balance_gets_one_clarifying_question_before_any_calculation(tmp_path):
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
    assert "30.000.000 đồng" in turn["assistant_text"]
    assert "số dư đã xác nhận trong hồ sơ" in text
    assert "bạn muốn xem theo hồ sơ hiện tại hay cập nhật số dư" in text
    assert text.count("?") == 1
    assert turn["events"] == []
    assert api.get("/plans", headers=headers).json()["plans"] == []
    assert api.get("/profile", headers=headers).json() == profile


def test_spend_ability_is_not_misread_as_current_balance(tmp_path):
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'spend-ability.db'}"))
    session = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat_id = api.post("/conversations", headers=headers).json()["id"]

    response = api.post(f"/conversations/{chat_id}/turns", headers=headers, json={
        "input_text": "Tôi có thể chi 5 triệu an toàn không?",
        "snapshot_id": profile["snapshot_id"],
    })

    assert response.status_code == 200
    turn = response.json()
    assert "5.000.000 đồng" in turn["assistant_text"]
    assert "không phải số dư hiện có" in turn["assistant_text"]
    assert turn["assistant_text"].count("?") == 1
    assert turn["events"] == []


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
    for _ in range(4):
        turn("Mình muốn kể thêm chuyện hôm nay")
    assert len(model.inputs[-1]["history"]) == 6
    assert model.inputs[-1]["history"][0]["text"] != "hello"
    before = len(model.inputs)
    balance_reply = turn("Tôi có 5 tr")
    assert "5.000.000 đồng" in balance_reply
    assert "số dư đã xác nhận trong hồ sơ" in balance_reply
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


@pytest.mark.parametrize("reply", [
    "Bạn nên đầu tư 10 nghìn đồng.",
    "Mình nghe đây? Bạn muốn kể gì?",
    "Mình đang lắng nghe. " + "a" * 281,
])
def test_social_model_output_is_capped_and_rejects_finance_or_multiple_questions(tmp_path, reply):
    api = TestClient(create_app(
        f"sqlite+pysqlite:///{tmp_path / 'social-guard.db'}", conversation_client=FixedReplyModel(reply),
    ))
    session = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat_id = api.post("/conversations", headers=headers).json()["id"]

    response = api.post(f"/conversations/{chat_id}/turns", headers=headers, json={
        "input_text": "Hôm nay mình thấy mệt", "snapshot_id": profile["snapshot_id"],
    })

    assert response.status_code == 200
    assert response.json()["assistant_text"] == "Mình đang nghe đây. Bạn kể thêm một chút nhé?"


def test_conversation_routes_purchase_turns_through_typed_tools_and_confirmation(tmp_path):
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'typed-chat.db'}"))
    session = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat_id = api.post("/conversations", headers=headers).json()["id"]

    def turn(text, workflow=None):
        body = {"input_text": text, "snapshot_id": profile["snapshot_id"]}
        if workflow:
            body.update(workflow)
        response = api.post(
            f"/conversations/{chat_id}/turns", headers=headers,
            json=body,
        )
        assert response.status_code == 200, response.text
        return response.json()

    first = turn("Mua laptop 25 triệu trả góp")
    assert first["events"] == []
    assert "mấy tháng?" in first["assistant_text"].casefold()
    assert "tổng phí" not in first["assistant_text"].casefold()
    assert first["assistant_text"].count("?") == 1

    interrupt = turn("Hôm nay mình hơi mệt")
    assert interrupt["events"] == []
    assert "kể thêm" in interrupt["assistant_text"].casefold()

    term = turn("12 tháng")
    assert term["events"] == []
    assert "tổng phí" in term["assistant_text"].casefold()
    assert term["assistant_text"].count("?") == 1
    simulation = turn("Miễn phí")
    assert simulation["events"][0]["type"] == "ui.cashflow"
    assert simulation["events"][0]["payload"]["source"] == "simulate_purchase"
    assert simulation["events"][0]["payload"]["scenario"]["amount_vnd"] == 25_000_000

    draft = turn("Tạo bản nháp")
    draft_event = next(event for event in draft["events"] if event["type"] == "ui.draft")
    assert draft_event["payload"]["status"] == "pending"
    assert api.get("/plans", headers=headers).json()["plans"] == []
    confirmation = api.post(
        f"/plans/{draft_event['payload']['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": str(uuid4())},
    )
    assert confirmation.status_code == 200
    assert len(api.get("/plans", headers=headers).json()["plans"]) == 1

def test_saved_conversation_frame_does_not_leak_to_new_chat(tmp_path):
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'scope.db'}"))
    session = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    first_id = api.post("/conversations", headers=headers).json()["id"]
    second_id = api.post("/conversations", headers=headers).json()["id"]

    def turn(conversation_id, text):
        response = api.post(f"/conversations/{conversation_id}/turns", headers=headers, json={
            "input_text": text, "snapshot_id": profile["snapshot_id"],
        })
        assert response.status_code == 200, response.text
        return response.json()

    start = turn(first_id, "Mua laptop 25 triệu trả góp")
    assert "mấy tháng?" in start["assistant_text"].casefold()
    other_chat = turn(second_id, "12 tháng")
    assert other_chat["events"] == []
    assert "tổng phí" not in other_chat["assistant_text"].casefold()
    resume = turn(first_id, "12 tháng")
    assert "tổng phí" in resume["assistant_text"].casefold()
    assert api.get(f"/conversations/{first_id}", headers=headers).json()["messages"][0]["text"] == (
        "Mua laptop 25 triệu trả góp"
    )


class FakeSpeechWorker:
    def __init__(self):
        self.text = None

    def open(self, path, data, content_type):
        assert path == "speech"
        assert content_type == "application/json"
        self.text = json.loads(data)["text"]
        stream = io.BytesIO(b"pcm")
        stream.headers = Message()
        stream.headers["Content-Type"] = PCM_MIME
        return stream


def test_saved_conversation_social_reply_is_available_to_speech(tmp_path, monkeypatch):
    worker = FakeSpeechWorker()
    monkeypatch.setattr(app_module.VoiceWorker, "from_env", classmethod(lambda cls: worker))
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'speech.db'}"))
    session = api.post("/demo/session").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat_id = api.post("/conversations", headers=headers).json()["id"]
    turn = api.post(f"/conversations/{chat_id}/turns", headers=headers, json={
        "input_text": "Xin chào", "snapshot_id": profile["snapshot_id"],
    }).json()

    speech = api.post("/voice/speech", headers=headers, json={
        "turn_id": turn["turn_id"], "snapshot_id": turn["snapshot_id"],
    })

    assert speech.status_code == 200
    assert speech.content == b"pcm"
    assert worker.text == turn["assistant_text"]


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
