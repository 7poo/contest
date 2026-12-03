from email.message import Message
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.voice_routes import MAX_PCM_BYTES, PCM_MIME, VoiceWorker


class WorkerReply(BytesIO):
    def __init__(self, body: bytes, content_type: str):
        super().__init__(body)
        self.headers = Message()
        self.headers["Content-Type"] = content_type

    def read1(self, size: int):
        return self.read(size)


@pytest.fixture
def connected_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("FINTWIN_VOICE_WORKER_URL", "http://localhost:8020")
    monkeypatch.setenv("FINTWIN_VOICE_WORKER_TOKEN", "test-worker-token")
    requests = []

    def fake_open(self, path, data, content_type):
        requests.append((path, data, content_type))
        if path == "transcribe":
            return WorkerReply(b'{"transcript":"Muc chi an toan?"}', "application/json")
        return WorkerReply(b"\x00\x00\x01\xff", PCM_MIME)

    monkeypatch.setattr(VoiceWorker, "open", fake_open)
    app = create_app(f"sqlite+pysqlite:///{tmp_path / 'voice.db'}", intent_interpreter=None)
    with TestClient(app) as client:
        yield client, requests


def _session(client):
    response = client.post("/demo/session", json={"profile_id": "standard"})
    assert response.status_code == 200
    created = response.json()
    return {"Authorization": f"Bearer {created['token']}"}, created["snapshot_id"]


def test_pcm_transcription_requires_auth_and_valid_bounded_audio(connected_worker):
    client, requests = connected_worker
    headers, _ = _session(client)
    assert client.post("/voice/transcribe", content=b"\x00\x00").status_code == 401
    assert client.post("/voice/transcribe", content=b"\x00\x00", headers=headers).status_code == 415

    audio_headers = {**headers, "Content-Type": PCM_MIME}
    assert client.post("/voice/transcribe", content=b"\x00", headers=audio_headers).status_code == 422
    oversized = b"\x00" * (MAX_PCM_BYTES + 2)
    assert client.post("/voice/transcribe", content=oversized, headers=audio_headers).status_code == 413
    assert requests == []
    response = client.post("/voice/transcribe", content=b"\x00\x00", headers=audio_headers)
    assert response.json() == {"transcript": "Muc chi an toan?"}
    assert requests == [("transcribe", b"\x00\x00", PCM_MIME)]


def test_speech_reads_only_latest_authenticated_agent_result(connected_worker):
    client, requests = connected_worker
    headers, snapshot = _session(client)
    other_headers, _ = _session(client)
    question = {"input_text": "Mức chi an toàn?", "snapshot_id": snapshot}
    first = client.post("/agent/turns", json=question, headers=headers)
    assert first.status_code == 200
    initial = {"turn_id": first.json()["turn_id"], "snapshot_id": snapshot}

    assert client.post("/voice/speech", json=initial).status_code == 401
    assert client.post("/voice/speech", json=initial, headers=other_headers).status_code == 409
    assert client.post("/voice/speech", json={**initial, "text": "Read me"}, headers=headers).status_code == 422
    assert requests == []

    response = client.post("/voice/speech", json=initial, headers=headers)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.content == b"\x00\x00\x01\xff"
    import json

    assert json.loads(requests[0][1]) == {"text": first.json()["assistant_text"]}

    assert client.post("/agent/turns", json=question, headers=headers).status_code == 200
    assert client.post("/voice/speech", json=initial, headers=headers).status_code == 409
    assert len(requests) == 1


def test_speech_sends_vnd_amounts_the_worker_can_read_without_changing_the_chat_text(connected_worker):
    import json
    import re

    client, requests = connected_worker
    headers, snapshot = _session(client)
    turn = client.post(
        "/agent/turns",
        json={"input_text": "Tháng 10/2026 tôi chi bao nhiêu?", "snapshot_id": snapshot},
        headers=headers,
    ).json()
    shown = turn["assistant_text"]
    assert re.search(r"[0-9],[0-9]{3},[0-9]{3} VND", shown)  # the chat keeps its own format

    response = client.post(
        "/voice/speech", json={"turn_id": turn["turn_id"], "snapshot_id": snapshot}, headers=headers
    )

    assert response.status_code == 200
    spoken = json.loads(requests[0][1])["text"]
    assert not re.search(r"[0-9],[0-9]{3}", spoken)
    assert re.search(r"[0-9]\.[0-9]{3}\.[0-9]{3} VND", spoken)
