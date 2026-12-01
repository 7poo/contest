"""API/WebSocket với thành phần giả (không cần GPU/model/key)."""
import json

from fastapi.testclient import TestClient
from voice_call.config import Settings
from voice_call.facts import StaticFactsProvider
from voice_call.llm import ScriptedLLM
from voice_call.server import Components, create_app
from voice_call.tts import FakeTTS


def client():
    s = Settings(llm_provider="deepseek", llm_api_key="x", fillers=False, out_sample_rate=24_000)
    comp = Components(settings=s, tts=FakeTTS(ms_per_char=20),
                      llm=ScriptedLLM(["Alô, con à? Mẹ đây. Tháng này con tiêu 18 triệu.",
                                       "Ơ hay, lý sự nhỉ."], ttft_s=0.01, tps=500),
                      facts=StaticFactsProvider({"standard": {"total_spent": 18_000_000}}),
                      profiles=["standard"])
    return TestClient(create_app(comp))


def test_session_returns_opening_text_before_call_and_validates_input():
    c = client()
    assert c.post("/voice-call/sessions", json={"persona": "nope"}).status_code == 422
    assert c.post("/voice-call/sessions", json={"profile_id": "other"}).status_code == 422
    r = c.post("/voice-call/sessions", json={"persona": "me_chong", "profile_id": "standard"}).json()
    assert r["opening_text"].startswith("Alô, con à?") and r["audio_format"] == "pcm_s16le"


def test_websocket_streams_opening_audio_then_answers_typed_turn():
    c = client()
    sid = c.post("/voice-call/sessions", json={}).json()["session_id"]
    with c.websocket_connect(f"/voice-call/sessions/{sid}/stream") as ws:
        got_audio, types = 0, []
        while got_audio < 2 or "turn.started" not in types:
            m = ws.receive()
            if m.get("bytes"):
                got_audio += 1
            elif m.get("text"):
                types.append(json.loads(m["text"])["type"])
        ws.send_text(json.dumps({"type": "user_text", "text": "Thì con kiếm được thì con tiêu"}))
        seen = {}
        while "assistant.text" not in seen or seen.get("assistant.text", {}).get("turn") != 1:
            m = ws.receive()
            if m.get("text"):
                e = json.loads(m["text"])
                seen[e["type"]] = e
        assert seen["transcript.final"]["text"].startswith("Thì con")
        assert seen["assistant.text"]["text"] == "Ơ hay, lý sự nhỉ."
        ws.send_text(json.dumps({"type": "hangup"}))


def test_unconnected_sessions_expire_instead_of_blocking_new_calls():
    s = Settings(llm_provider="deepseek", llm_api_key="x", fillers=False, max_sessions=1, session_ttl_s=0)
    comp = Components(settings=s, tts=FakeTTS(), llm=ScriptedLLM(["Alô."], ttft_s=0, tps=1000),
                      facts=StaticFactsProvider({"standard": {}}), profiles=["standard"])
    c = TestClient(create_app(comp))
    assert c.post("/voice-call/sessions", json={}).status_code == 200
    assert c.post("/voice-call/sessions", json={}).status_code == 200   # phiên treo đã bị dọn


def test_oversized_and_malformed_messages_are_ignored():
    c = client()
    sid = c.post("/voice-call/sessions", json={}).json()["session_id"]
    with c.websocket_connect(f"/voice-call/sessions/{sid}/stream") as ws:
        ws.send_bytes(b"\x00" * (65 * 1024))
        ws.send_text("{không phải json")
        ws.send_text(json.dumps({"type": "user_text", "text": "Thì con kiếm được thì con tiêu"}))
        while True:
            m = ws.receive()
            if m.get("text") and json.loads(m["text"])["type"] == "transcript.final":
                break
        ws.send_text(json.dumps({"type": "hangup"}))
