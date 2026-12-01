import asyncio
import json
import threading

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect
from voice_call.worker import (
    MAX_AUDIO_BYTES,
    MAX_SPEECH_CHARS,
    PCM_MEDIA_TYPE,
    create_app,
)

AUTH = {"Authorization": "Bearer test-service-token"}
AUDIO_HEADERS = {**AUTH, "Content-Type": PCM_MEDIA_TYPE}
TRANSCRIBE = "/internal/voice/transcribe"
SPEECH = "/internal/voice/speech"


class Transcriber:
    def __init__(self):
        self.calls = []

    def transcribe(self, samples):
        self.calls.append(samples)
        return "  hai triệu rưỡi "


class Speaker:
    sample_rate = 24_000

    def __init__(self):
        self.calls = []
        self.closed = 0

    def voice_for(self, preferred):
        return "preset"

    def stream(self, text, voice):
        self.calls.append((text, voice))
        try:
            yield np.array([-1.1, 0, 0.5], dtype=np.float32)
            yield np.array([1.1], dtype=np.float32)
        finally:
            self.closed += 1


def unavailable():
    raise RuntimeError("private model error")


def test_private_transcription_validates_pcm_before_loading_and_needs_no_tts():
    loads = []
    engine = Transcriber()

    def load():
        loads.append(True)
        return engine

    app = create_app(
        token="test-service-token", transcriber_factory=load, speaker_factory=unavailable
    )
    with TestClient(app) as client:
        assert client.post(TRANSCRIBE, content=b"\0\0").status_code == 401
        assert client.post(TRANSCRIBE, headers=AUTH, content=b"\0\0").status_code == 422
        assert client.post(TRANSCRIBE, headers=AUDIO_HEADERS, content=b"").status_code == 422
        assert client.post(TRANSCRIBE, headers=AUDIO_HEADERS, content=b"\0").status_code == 422
        oversized = iter([b"\0" * MAX_AUDIO_BYTES, b"\0\0"])
        assert client.post(TRANSCRIBE, headers=AUDIO_HEADERS, content=oversized).status_code == 413
        assert loads == []

        pcm = np.array([-32768, 0, 16384], dtype="<i2").tobytes()
        response = client.post(TRANSCRIBE, headers=AUDIO_HEADERS, content=pcm)
        assert response.status_code == 200
        assert response.json() == {"transcript": "hai triệu rưỡi"}
        assert response.headers["Cache-Control"] == "no-store"
        assert client.post(TRANSCRIBE, headers=AUDIO_HEADERS, content=pcm).status_code == 200
    assert loads == [True]
    np.testing.assert_array_equal(engine.calls[0], np.array([-1, 0, .5], dtype=np.float32))


def test_private_speech_validates_request_and_streams_pcm_without_stt():
    engine = Speaker()
    app = create_app(
        token="test-service-token", transcriber_factory=unavailable, speaker_factory=lambda: engine
    )
    with TestClient(app) as client:
        assert client.post(SPEECH, json={"text": "xin chào"}).status_code == 401
        for payload in (
            {"text": " "},
            {"text": ["xin chào"]},
            {"text": "xin chào", "voice": "other"},
            {"text": "x" * (MAX_SPEECH_CHARS + 1)},
            {"text": "25,5 đồng"},
            {"text": "31/02/2026"},
        ):
            response = client.post(SPEECH, headers=AUTH, json=payload)
            assert response.status_code == 422
            assert response.json() == {"detail": "invalid_speech_text"}
        assert engine.calls == []

        with client.stream("POST", SPEECH, headers=AUTH, json={"text": "  xin chào  "}) as response:
            assert response.status_code == 200
            assert response.headers["Content-Type"] == PCM_MEDIA_TYPE
            assert response.headers["Cache-Control"] == "no-store"
            np.testing.assert_array_equal(
                np.frombuffer(response.read(), dtype="<i2"), [-32767, 0, 16384, 32767]
            )
    assert engine.calls == [("xin chào", "preset")]
    assert engine.closed == 1


def test_missing_provider_returns_generic_error_and_releases_slots():
    app = create_app(
        token="test-service-token", transcriber_factory=unavailable, speaker_factory=unavailable
    )
    with TestClient(app) as client:
        for _ in range(2):
            stt = client.post(TRANSCRIBE, headers=AUDIO_HEADERS, content=b"\0\0")
            tts = client.post(SPEECH, headers=AUTH, json={"text": "xin chào"})
            assert stt.status_code == tts.status_code == 503
            assert stt.json() == {"detail": "voice_transcriber_unavailable"}
            assert tts.json() == {"detail": "voice_speaker_unavailable"}


def speech_scope():
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": SPEECH,
        "query_string": b"",
        "headers": [
            (b"authorization", AUTH["Authorization"].encode()),
            (b"content-type", b"application/json"),
        ],
    }


@pytest.mark.parametrize("disconnect_queued", [False, True])
def test_tts_queue_admits_one_waiter_and_releases_on_disconnect(disconnect_queued):
    started = threading.Event()
    release = threading.Event()

    class BlockingSpeaker(Speaker):
        def stream(self, text, voice):
            if text == "active":
                started.set()
                assert release.wait(timeout=5)
            yield from super().stream(text, voice)

    engine = BlockingSpeaker()
    app = create_app(token="test-service-token", speaker_factory=lambda: engine)

    async def exercise_queue():
        watched = asyncio.Event()
        disconnect = asyncio.Event()

        async def call(text):
            body_sent = False
            status = None

            async def receive():
                nonlocal body_sent
                if not body_sent:
                    body_sent = True
                    return {"type": "http.request", "body": json.dumps({"text": text}).encode()}
                if text == "queued":
                    watched.set()
                    await disconnect.wait()
                    return {"type": "http.disconnect"}
                await asyncio.Event().wait()

            async def send(message):
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]

            await app(speech_scope(), receive, send)
            return status

        active = asyncio.create_task(call("active"))
        try:
            assert await asyncio.to_thread(started.wait, 5)
            queued = asyncio.create_task(call("queued"))
            await asyncio.wait_for(watched.wait(), 5)
            assert await call("overflow") == 429
            if disconnect_queued:
                disconnect.set()
                assert await asyncio.wait_for(queued, 5) == 400
        finally:
            release.set()
        assert await active == 200
        if not disconnect_queued:
            assert await queued == 200
        assert await call("after") == 200

    asyncio.run(exercise_queue())
    expected = ["active", "after"] if disconnect_queued else ["active", "queued", "after"]
    assert [text for text, _ in engine.calls] == expected


def test_worker_closes_tts_decoder_when_send_fails():
    engine = Speaker()
    app = create_app(token="test-service-token", speaker_factory=lambda: engine)

    async def disconnect_before_first_audio():
        async def receive():
            return {"type": "http.request", "body": b'{"text":"test"}'}

        async def send(message):
            if message["type"] == "http.response.start":
                assert message["status"] == 200
            elif message["type"] == "http.response.body":
                raise OSError("test disconnect")

        with pytest.raises((ClientDisconnect, OSError)):
            await app(speech_scope(), receive, send)

    asyncio.run(disconnect_before_first_audio())
    assert engine.closed == 1
    with TestClient(app) as client:
        assert client.post(SPEECH, headers=AUTH, json={"text": "test"}).status_code == 200
    assert engine.closed == 2
