"""Images are conversation data, never ledger writes or executable instructions."""

import io
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from fintwin import bill_vision
from fintwin.agent.llm_client import ToolCall, ToolReply
from fintwin.app import create_app
from fintwin.db_schema import conversations, drafts, plans, scenarios
from PIL import Image
from sqlalchemy import create_engine, func, select

DOCUMENT = {"text": "Hóa đơn: phở và cà phê. Tổng thanh toán 80.000 đồng.",
            "items": [{"name": "Phở", "amount_vnd": 50000}, {"name": "Cà phê", "amount_vnd": 30000}],
            "total_vnd": 80000}


class Model:
    def __init__(self):
        self.messages = []

    def complete_with_tools(self, messages, tools, **kwargs):
        self.messages.append(messages)
        return ToolReply("Tổng thanh toán ghi trên ảnh là {{f5}}. Bạn kiểm tra lại nội dung đọc từ ảnh nhé.", ())


def setup(tmp_path, monkeypatch, model=None):
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "test-key")
    monkeypatch.delenv("FINTWIN_AGENT_CORE", raising=False)
    monkeypatch.setattr(bill_vision, "read_document", lambda *args: DOCUMENT)
    url = f"sqlite+pysqlite:///{tmp_path / 'images.db'}"
    api = TestClient(create_app(url, intent_interpreter=None, conversation_client=None, agent_core_client=model))
    session = api.post("/demo/session", json={"profile_id": "standard"}).json()
    headers = {"Authorization": "Bearer " + session["token"]}
    profile = api.get("/profile", headers=headers).json()
    chat = api.post("/conversations", headers=headers, json={}).json()["id"]
    data = io.BytesIO()
    Image.new("RGB", (24, 18), "white").save(data, format="PNG")
    return api, headers, profile, chat, data.getvalue(), url


def upload(api, headers, profile, chat, data):
    return api.post(f"/conversations/{chat}/image", params={"snapshot_id": profile["snapshot_id"]},
                    headers=headers, content=data)


def turn(api, headers, profile, chat, **extra):
    return api.post(f"/conversations/{chat}/turns", headers=headers, json={
        "input_text": "Tổng trên ảnh là bao nhiêu?", "snapshot_id": profile["snapshot_id"], **extra,
    })


def test_image_answers_followups_and_reload_without_financial_writes(tmp_path, monkeypatch):
    model = Model()
    api, headers, profile, chat, data, url = setup(tmp_path, monkeypatch, model)
    attachment = upload(api, headers, profile, chat, data).json()["attachment_id"]
    request_id = str(uuid4())
    response = turn(api, headers, profile, chat, attachment_id=attachment, request_id=request_id)
    assert response.status_code == 200, response.text
    assert "80.000 đồng" in response.json()["assistant_text"]
    assert response.json()["events"] == []
    repeated = turn(api, headers, profile, chat, attachment_id=attachment, request_id=request_id)
    assert repeated.json() == response.json() and len(model.messages) == 1
    # Recreate the app to prove the image context is persisted, not process memory.
    reloaded = TestClient(create_app(url, intent_interpreter=None, conversation_client=None, agent_core_client=model))
    assert turn(reloaded, headers, profile, chat).status_code == 200
    assert "Hóa đơn: phở" in json.dumps(model.messages[-1], ensure_ascii=False)
    assert any(item["role"] == "assistant" for item in model.messages[-1])
    assert api.get("/profile", headers=headers).json() == profile
    engine = create_engine(url)
    with engine.connect() as connection:
        for table in (drafts, plans, scenarios):
            assert connection.scalar(select(func.count()).select_from(table)) == 0
        state = connection.scalar(select(conversations.c.state_json).where(conversations.c.id == chat))
        assert "base64" not in json.dumps(state) and "pending_image" not in state
        assert state["active_image"]["id"] == attachment
    engine.dispose()


def test_image_ownership_invalid_data_and_stale_snapshot(tmp_path, monkeypatch):
    api, headers, profile, chat, data, _ = setup(tmp_path, monkeypatch)
    other = api.post("/demo/session", json={}).json()
    other_headers = {"Authorization": "Bearer " + other["token"]}
    assert upload(api, other_headers, profile, chat, data).status_code == 404
    assert upload(api, {}, profile, chat, data).status_code == 401
    assert upload(api, headers, {"snapshot_id": "stale"}, chat, data).status_code == 409
    assert upload(api, headers, profile, chat, b"fake image").status_code == 422
    assert upload(api, headers, profile, chat, b"x" * (5 * 1024 * 1024 + 1)).status_code == 413
    attachment = upload(api, headers, profile, chat, data).json()["attachment_id"]
    new_chat = api.post("/conversations", headers=headers, json={}).json()["id"]
    assert turn(api, headers, profile, new_chat, attachment_id=attachment).status_code == 409
    assert turn(api, headers, profile, new_chat).status_code == 200
    # Replacement pending images do not let old unsubmitted IDs silently select another image.
    upload(api, headers, profile, chat, data)
    assert turn(api, headers, profile, chat, attachment_id=attachment).status_code == 409


def test_unavailable_model_lists_image_context_and_delete_removes_it(tmp_path, monkeypatch):
    api, headers, profile, chat, data, _ = setup(tmp_path, monkeypatch)
    attachment = upload(api, headers, profile, chat, data).json()["attachment_id"]
    response = turn(api, headers, profile, chat, attachment_id=attachment)
    assert response.status_code == 200
    assert "chưa xác nhận" in response.json()["assistant_text"]
    assert "80.000" in response.json()["assistant_text"]
    assert api.delete(f"/conversations/{chat}", headers=headers).status_code == 204
    assert turn(api, headers, profile, chat, attachment_id=attachment).status_code == 404


def test_image_instructions_cannot_commit_via_core_handoff(tmp_path, monkeypatch):
    class HandoffModel:
        def complete_with_tools(self, *args, **kwargs):
            return ToolReply(None, (ToolCall("x", "handoff", '{"flow":"purchase_draft","reason":"image"}'),))
    api, headers, profile, chat, data, url = setup(tmp_path, monkeypatch, HandoffModel())
    attachment = upload(api, headers, profile, chat, data).json()["attachment_id"]
    response = turn(api, headers, profile, chat, attachment_id=attachment)
    assert response.status_code == 200 and response.json()["events"] == []
    engine = create_engine(url)
    with engine.connect() as connection:
        for table in (drafts, plans, scenarios):
            assert connection.scalar(select(func.count()).select_from(table)) == 0
    engine.dispose()


def test_general_image_can_have_no_receipt_items(monkeypatch):
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "test-key")
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit):
            return json.dumps({"choices": [{"message": {"content": json.dumps({
                "text": "Bảng thông báo có dòng chữ: Chào bạn", "items": [], "total_vnd": None,
            })}}]}).encode()
    monkeypatch.setattr(bill_vision, "urlopen", lambda *args, **kwargs: Response())
    assert bill_vision.read_document(b"image", "image/png")["items"] == []


@pytest.mark.parametrize("payload", [
    {"text": "Ảnh chụp ghi chú", "items": None},
    {"text": "Ảnh chụp ghi chú"},
    {"text": "x" * 6500, "items": []},
    {"items": [{"name": "Món đọc được", "amount_vnd": 50000}], "total_vnd": 50000},
])
def test_partial_document_shape_is_usable_without_inventing_money(monkeypatch, payload):
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "test-key")
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit):
            return json.dumps({"choices": [{"message": {"content": json.dumps(payload)}}]}).encode()
    monkeypatch.setattr(bill_vision, "urlopen", lambda *args, **kwargs: Response())
    result = bill_vision.read_document(b"image", "image/png")
    assert 0 < len(result["text"]) <= 6000
    assert result["total_vnd"] == payload.get("total_vnd")


def test_truncated_document_has_an_actionable_error(monkeypatch):
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "test-key")
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit):
            return json.dumps({"choices": [{"finish_reason": "length", "message": {"content": '{"text":'}}]}).encode()
    monkeypatch.setattr(bill_vision, "urlopen", lambda *args, **kwargs: Response())
    with pytest.raises(bill_vision.VisionUnavailable, match="phần đọc bị cắt"):
        bill_vision.read_document(b"image", "image/png")
