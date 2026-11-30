"""Route tests for authenticated, budget-bounded Realtime session setup."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from fintwin import realtime_routes
from fintwin.app import create_app

OFFER = (
    "v=0\r\n"
    "o=- 0 0 IN IP4 127.0.0.1\r\n"
    "s=-\r\n"
    "t=0 0\r\n"
    "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
    "a=ice-ufrag:client123\r\n"
)
ANSWER = (
    "v=0\r\n"
    "o=- 1 1 IN IP4 127.0.0.1\r\n"
    "s=-\r\n"
    "t=0 0\r\n"
    "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
    "a=ice-ufrag:provider123\r\n"
)


def _client(tmp_path, monkeypatch, *, rate_limit="3"):
    monkeypatch.setenv("FINTWIN_REALTIME_ENABLED", "true")
    monkeypatch.setenv("FINTWIN_REALTIME_SESSION_RATE_LIMIT", rate_limit)
    monkeypatch.setenv("FINTWIN_REALTIME_SESSION_RATE_WINDOW_S", "3600")
    monkeypatch.setenv("OPENAI_API_KEY", "server-only-test-key")
    return TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'realtime.db'}"))


def _session(client):
    data = client.post("/demo/session").json()
    return data, {"Authorization": f"Bearer {data['token']}"}


def _fake_create(_offer, _key, _safety_identifier):
    return realtime_routes.ProviderCall(sdp_answer=ANSWER, call_id="call_123")


def test_authentication_happens_before_provider_key_lookup(tmp_path, monkeypatch):
    api = _client(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(realtime_routes, "get_provider_api_key", lambda: calls.append("key"))
    monkeypatch.setattr(realtime_routes, "create_provider_call", lambda *_args: calls.append("provider"))

    response = api.post("/realtime/session", json={"sdp_offer": OFFER})

    assert response.status_code == 401
    assert calls == []


def test_missing_runtime_key_is_safe_fallback_after_auth(tmp_path, monkeypatch):
    api = _client(tmp_path, monkeypatch)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("FINTWIN_OPENAI_API_KEY", raising=False)
    _, headers = _session(api)
    called = []
    monkeypatch.setattr(realtime_routes, "create_provider_call", lambda *_args: called.append(True))

    response = api.post("/realtime/session", headers=headers, json={"sdp_offer": OFFER})

    assert response.status_code == 503
    assert response.json() == {"detail": "realtime voice is unavailable"}
    assert called == []


def test_handshake_uses_server_key_and_returns_only_answer_and_internal_id(tmp_path, monkeypatch):
    api = _client(tmp_path, monkeypatch)
    data, headers = _session(api)
    received = []

    def create(offer, key, safety_identifier):
        received.append((offer, key, safety_identifier))
        return _fake_create(offer, key, safety_identifier)

    monkeypatch.setattr(realtime_routes, "create_provider_call", create)
    response = api.post("/realtime/session", headers=headers, json={"sdp_offer": OFFER})

    assert response.status_code == 200
    assert response.json()["sdp_answer"] == ANSWER
    assert response.json()["realtime_session_id"] != "call_123"
    assert set(response.json()) == {"sdp_answer", "realtime_session_id"}
    assert "server-only-test-key" not in response.text
    assert received == [
        (OFFER, "server-only-test-key", hashlib.sha256(data["session_id"].encode()).hexdigest())
    ]


def test_provider_session_is_transcription_only_and_has_no_tool_authority():
    body, content_type = realtime_routes._multipart_offer(OFFER)
    text = body.decode("ascii")
    session_part = text.split('name="session"\r\nContent-Type: application/json\r\n\r\n', 1)[1]
    session_config = json.loads(session_part.split("\r\n--", 1)[0])

    assert content_type.startswith("multipart/form-data; boundary=")
    assert 'name="sdp"; filename="offer.sdp"' in text
    assert session_config["type"] == "realtime"
    assert session_config["audio"]["input"]["transcription"]["model"] == "gpt-live-transcribe"
    assert session_config["audio"]["input"]["turn_detection"] is None
    assert session_config["tools"] == []
    assert session_config["tool_choice"] == "none"
    assert session_config["output_modalities"] == ["text"]
    assert session_config["instructions"] == ""
    assert session_config["tracing"] is None
    assert "response.create" not in text


@pytest.mark.parametrize(
    "sdp_offer",
    [
        "not an SDP offer with enough bytes to pass the minimum length",
        "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n",
        "v=0\r\na=ice-ufrag:missing-audio\r\n" + ("x" * (realtime_routes.MAX_SDP_BYTES + 1)),
    ],
    ids=["not-sdp", "missing-ice", "oversized"],
)
def test_invalid_or_oversized_sdp_is_rejected_before_provider_key_lookup(
    tmp_path, monkeypatch, sdp_offer
):
    api = _client(tmp_path, monkeypatch)
    _, headers = _session(api)
    key_calls = []
    monkeypatch.setattr(realtime_routes, "get_provider_api_key", lambda: key_calls.append(True))
    response = api.post("/realtime/session", headers=headers, json={"sdp_offer": sdp_offer})

    assert response.status_code == 422
    assert "client123" not in response.text
    assert "x" * 40 not in response.text
    assert key_calls == []


def test_upstream_body_and_credentials_are_not_returned_to_browser(tmp_path, monkeypatch):
    api = _client(tmp_path, monkeypatch)
    _, headers = _session(api)

    def reject(*_args):
        raise realtime_routes.ProviderRequestFailed("upstream-secret-response-body")

    monkeypatch.setattr(realtime_routes, "create_provider_call", reject)
    response = api.post("/realtime/session", headers=headers, json={"sdp_offer": OFFER})

    assert response.status_code == 502
    assert response.json() == {"detail": "realtime provider unavailable"}
    assert "upstream-secret-response-body" not in response.text
    assert "server-only-test-key" not in response.text


def test_session_create_quota_is_scoped_to_authenticated_session(tmp_path, monkeypatch):
    api = _client(tmp_path, monkeypatch, rate_limit="1")
    _, first_headers = _session(api)
    _, second_headers = _session(api)
    create_calls = []
    monkeypatch.setattr(
        realtime_routes,
        "create_provider_call",
        lambda *_args: (create_calls.append(True) or _fake_create(*_args)),
    )

    first = api.post("/realtime/session", headers=first_headers, json={"sdp_offer": OFFER})
    over_quota = api.post("/realtime/session", headers=first_headers, json={"sdp_offer": OFFER})
    other_owner = api.post("/realtime/session", headers=second_headers, json={"sdp_offer": OFFER})

    assert first.status_code == 200
    assert over_quota.status_code == 429
    assert other_owner.status_code == 200
    assert len(create_calls) == 2


def test_close_is_owner_checked_idempotent_and_retries_transient_failure(tmp_path, monkeypatch):
    api = _client(tmp_path, monkeypatch)
    _, owner_headers = _session(api)
    _, foreign_headers = _session(api)
    monkeypatch.setattr(realtime_routes, "create_provider_call", _fake_create)
    created = api.post("/realtime/session", headers=owner_headers, json={"sdp_offer": OFFER}).json()
    session_id = created["realtime_session_id"]
    hangups = []

    def hangup(call_id, key):
        hangups.append((call_id, key))
        if len(hangups) == 1:
            raise realtime_routes.ProviderRequestFailed("private upstream detail")

    monkeypatch.setattr(realtime_routes, "hangup_provider_call", hangup)
    path = f"/realtime/session/{session_id}/close"

    foreign = api.post(path, headers=foreign_headers)
    failed = api.post(path, headers=owner_headers)
    retried = api.post(path, headers=owner_headers)
    replay = api.post(path, headers=owner_headers)

    assert foreign.status_code == 404
    assert failed.status_code == 502
    assert "private upstream detail" not in failed.text
    assert retried.status_code == 204
    assert replay.status_code == 204
    assert hangups == [("call_123", "server-only-test-key")] * 2


@pytest.mark.parametrize(
    "location",
    [
        "https://attacker.example/v1/realtime/calls/call_123",
        "https://api.openai.com/v1/realtime/calls/call_123?next=https://attacker.example",
        "https://api.openai.com/v1/realtime/calls/call_123/extra",
    ],
)
def test_provider_location_must_be_fixed_origin_and_call_path(location):
    with pytest.raises(realtime_routes.ProviderRequestFailed):
        realtime_routes._call_id_from_location(location)

