"""POST /voice/transcribe and the voice input pipeline, with a fake recognizer (no model needed).

Business invariants under test: auth before any audio work, bounded input, silence never reaches
the recognizer (no invented text), amounts are candidates with ambiguity surfaced, and nothing
about the utterance is persisted.
"""

import numpy as np
import pytest
from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.repository import list_audit_events
from fintwin.voice.audio import MAX_BYTES, AudioRejected, decode_wav, encode_wav
from fintwin.voice.pipeline import VoiceInputPipeline
from fintwin.voice.stt import EnergyDetector
from sqlalchemy import create_engine

SR = 16_000


class FakeRecognizer:
    name = "fake"

    def __init__(self, text="tôi mua điện thoại hai mươi lăm triệu"):
        self.text = text
        self.calls: list[int] = []

    def transcribe(self, samples):
        self.calls.append(len(samples))
        return self.text


def tone(seconds, rate=SR, amp=0.3, freq=220.0):
    t = np.arange(int(seconds * rate)) / rate
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def utterance(lead=1.0, speech=1.0, tail=1.0, rate=SR):
    rng = np.random.default_rng(0)
    quiet = lambda s: (rng.standard_normal(int(s * rate)) * 1e-4).astype(np.float32)
    return np.concatenate([quiet(lead), tone(speech, rate), quiet(tail)])


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("FINTWIN_VOICE_RATE_LIMIT", "5")
    rec = FakeRecognizer()
    url = f"sqlite+pysqlite:///{tmp_path / 'v.db'}"
    api = TestClient(create_app(url, voice_pipeline=VoiceInputPipeline(rec, EnergyDetector())))
    data = api.post("/demo/session").json()
    return api, {"Authorization": f"Bearer {data['token']}"}, rec, url, data["session_id"]


def post(api, headers, body, ctype="audio/wav"):
    return api.post("/voice/transcribe", content=body, headers={**headers, "Content-Type": ctype})


def test_requires_bearer_before_touching_audio(setup):
    api, _, rec, _, _ = setup
    r = post(api, {}, encode_wav(utterance()))
    assert r.status_code == 401
    assert rec.calls == []


def test_speech_returns_transcript_and_amount_candidates(setup):
    api, h, _, _, _ = setup
    r = post(api, h, encode_wav(utterance()))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["transcript"] == "tôi mua điện thoại hai mươi lăm triệu"
    assert body["amount_candidates_vnd"] == [25_000_000]
    assert body["amount_ambiguous"] is False
    assert body["needs_clarification"] == []
    assert body["trust"] == "untrusted_transcript"


def test_silence_never_reaches_the_recognizer(setup):
    api, h, rec, _, _ = setup
    silent = (np.random.default_rng(1).standard_normal(3 * SR) * 1e-4).astype(np.float32)
    r = post(api, h, encode_wav(silent))
    assert r.status_code == 200
    assert r.json()["speech_detected"] is False
    assert r.json()["transcript"] == ""
    assert r.json()["needs_clarification"] == ["no_speech"]
    assert rec.calls == []


def test_recognizer_only_sees_the_speech_region(setup):
    api, h, rec, _, _ = setup
    post(api, h, encode_wav(utterance(lead=3.0, speech=1.0, tail=3.0)))
    assert len(rec.calls) == 1
    assert rec.calls[0] < 2.0 * SR  # 7 s upload cropped to ~1 s speech + padding


def test_ambiguous_amount_asks_for_clarification(tmp_path):
    rec = FakeRecognizer("tôi mua máy hai năm triệu được không")
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'a.db'}",
                                voice_pipeline=VoiceInputPipeline(rec, EnergyDetector())))
    h = {"Authorization": f"Bearer {api.post('/demo/session').json()['token']}"}
    body = post(api, h, encode_wav(utterance())).json()
    assert body["amount_ambiguous"] is True
    assert body["amount_candidates_vnd"] == []
    assert "amount_ambiguous" in body["needs_clarification"]


def test_number_without_unit_asks_instead_of_guessing(tmp_path):
    # Recognizer dropped the spoken "k": never guess nghìn, flag it for the user.
    rec = FakeRecognizer("nạp điện thoại năm trăm")
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'm.db'}",
                                voice_pipeline=VoiceInputPipeline(rec, EnergyDetector())))
    h = {"Authorization": f"Bearer {api.post('/demo/session').json()['token']}"}
    body = post(api, h, encode_wav(utterance())).json()
    assert body["amount_candidates_vnd"] == []
    assert body["amount_unit_missing"] is True
    assert "amount_unit_missing" in body["needs_clarification"]


@pytest.mark.parametrize(
    ("body", "ctype", "status"),
    [
        (b"not audio at all", "audio/wav", 415),
        (b"RIFF\x00\x00\x00\x00WAVEjunkjunkjunkjunkjunkjunkjunkjunkjunkjunk", "audio/wav", 415),
        (encode_wav(tone(0.1)), "audio/wav", 422),  # too short
        (encode_wav(tone(31.0)), "audio/wav", 413),  # too long
        (encode_wav(tone(1.0)), "audio/webm", 415),  # compressed formats are rejected
        (encode_wav(tone(1.0)), "application/json", 415),
    ],
    ids=["garbage", "bad-riff", "too-short", "too-long", "webm", "json"],
)
def test_rejects_unusable_audio(setup, body, ctype, status):
    api, h, rec, _, _ = setup
    assert post(api, h, body, ctype).status_code == status
    assert rec.calls == []


def test_rejects_oversized_body_without_decoding(setup):
    api, h, rec, _, _ = setup
    r = post(api, h, b"RIFF" + b"\x00" * (MAX_BYTES + 10))
    assert r.status_code == 413
    assert rec.calls == []


def test_rate_limited_per_session(setup):
    api, h, _, _, _ = setup
    codes = [post(api, h, encode_wav(utterance(0.2, 0.5, 0.2))).status_code for _ in range(6)]
    assert codes[:5] == [200] * 5
    assert codes[5] == 429


def test_nothing_about_the_utterance_is_persisted(setup):
    api, h, _, url, session_id = setup
    post(api, h, encode_wav(utterance()))
    with create_engine(url).connect() as conn:
        events = list_audit_events(conn, session_id=session_id)
    assert not any("voice" in str(e) or "triệu" in str(e) for e in events)


def test_unavailable_engine_is_503_and_other_routes_still_work(tmp_path, monkeypatch):
    monkeypatch.setenv("FINTWIN_VOICE_MODEL_DIR", str(tmp_path / "no-models"))
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'u.db'}"))
    h = {"Authorization": f"Bearer {api.post('/demo/session').json()['token']}"}
    assert post(api, h, encode_wav(utterance())).status_code == 503
    assert api.get("/profile", headers=h).status_code == 200


def test_long_pause_is_not_fed_to_the_recognizer():
    # The model invents words in mid-sentence silence; speech on each side is decoded alone.
    rec = FakeRecognizer("phần")
    rng = np.random.default_rng(0)
    quiet = lambda s: (rng.standard_normal(int(s * SR)) * 1e-4).astype(np.float32)
    audio = np.concatenate([quiet(0.5), tone(1.0), quiet(2.0), tone(1.0), quiet(0.5)])
    result = VoiceInputPipeline(rec, EnergyDetector()).process(encode_wav(audio))
    assert len(rec.calls) == 2
    assert all(n < 1.6 * SR for n in rec.calls)  # each piece: speech + padding, no 2 s gap
    assert result.transcript == "phần phần"


def test_gap_with_missed_weak_speech_is_not_cut():
    # VAD can miss weak words (phone band, reverb); a gap that still has energy stays in the span.
    class FixedDetector:
        name = "fixed"

        def segments(self, samples):
            return [(SR // 2, 3 * SR // 2), (7 * SR // 2, 9 * SR // 2)]

    rec = FakeRecognizer()
    audio = np.concatenate([np.zeros(SR // 2, np.float32), tone(1.0), tone(2.0, amp=0.03),  # -20 dB "gap"
                            tone(1.0), np.zeros(SR // 2, np.float32)])
    VoiceInputPipeline(rec, FixedDetector()).process(encode_wav(audio))
    assert len(rec.calls) == 1


def test_short_pause_stays_in_one_piece():
    rec = FakeRecognizer()
    rng = np.random.default_rng(0)
    quiet = lambda s: (rng.standard_normal(int(s * SR)) * 1e-4).astype(np.float32)
    audio = np.concatenate([quiet(0.5), tone(1.0), quiet(0.5), tone(1.0), quiet(0.5)])
    VoiceInputPipeline(rec, EnergyDetector()).process(encode_wav(audio))
    assert len(rec.calls) == 1


class SequenceRecognizer(FakeRecognizer):
    """Returns the given texts in turn: the first is the main decode, then the re-decodes."""

    def __init__(self, *texts):
        super().__init__(texts[0])
        self.texts = list(texts)

    def transcribe(self, samples):
        self.calls.append(len(samples))
        return self.texts[min(len(self.calls), len(self.texts)) - 1]


def test_amount_heard_differently_on_re_decode_is_flagged_with_alternatives(tmp_path):
    # Babble can turn "hai mươi lăm" into "mười lăm" with no other sign; a re-decode at another
    # speed that disagrees must surface both readings instead of one confident wrong number.
    rec = SequenceRecognizer("mua điện thoại hai mươi lăm triệu", "mua điện thoại mười lăm triệu",
                             "mua điện thoại hai mươi lăm triệu")
    pipe = VoiceInputPipeline(rec, EnergyDetector(), amount_check=True)
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'c.db'}", voice_pipeline=pipe))
    h = {"Authorization": f"Bearer {api.post('/demo/session').json()['token']}"}
    body = post(api, h, encode_wav(utterance())).json()
    assert body["amount_candidates_vnd"] == [25_000_000]
    assert body["amount_uncertain"] is True
    assert body["amount_alternatives_vnd"] == [15_000_000]
    assert "amount_uncertain" in body["needs_clarification"]
    assert rec.calls[1] > rec.calls[0] > rec.calls[2]  # re-decodes see slowed and sped-up audio


def test_amount_heard_the_same_on_re_decode_is_not_flagged():
    rec = FakeRecognizer("mua điện thoại hai mươi lăm triệu")
    result = VoiceInputPipeline(rec, EnergyDetector(), amount_check=True).process(encode_wav(utterance()))
    assert len(rec.calls) == 3
    assert not result.amount_uncertain and result.amount_alternatives_vnd == []
    assert result.needs_clarification == []


def test_no_amount_means_no_extra_decoding():
    rec = FakeRecognizer("số dư của tôi còn bao nhiêu")
    VoiceInputPipeline(rec, EnergyDetector(), amount_check=True).process(encode_wav(utterance()))
    assert len(rec.calls) == 1


def _counting_loader(monkeypatch, delay=0.0):
    import threading
    import time

    import fintwin.voice.pipeline as pipeline_mod

    calls = []
    ready = threading.Event()

    def fake_from_env():
        calls.append(1)
        time.sleep(delay)
        ready.set()
        return VoiceInputPipeline(FakeRecognizer(), EnergyDetector())

    monkeypatch.setattr(pipeline_mod, "pipeline_from_env", fake_from_env)
    return calls, ready


def test_concurrent_first_requests_load_the_model_once(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    calls, _ = _counting_loader(monkeypatch, delay=0.3)
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'c.db'}"))
    h = {"Authorization": f"Bearer {api.post('/demo/session').json()['token']}"}
    with ThreadPoolExecutor(4) as ex:
        codes = list(ex.map(lambda _: post(api, h, encode_wav(utterance())).status_code, range(4)))
    assert codes == [200] * 4
    assert len(calls) == 1


def test_preload_loads_the_model_before_the_first_request(tmp_path, monkeypatch):
    calls, ready = _counting_loader(monkeypatch)
    monkeypatch.setenv("FINTWIN_VOICE_PRELOAD", "1")
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'p.db'}"))
    assert ready.wait(5), "preload thread did not load the pipeline"
    h = {"Authorization": f"Bearer {api.post('/demo/session').json()['token']}"}
    assert post(api, h, encode_wav(utterance())).status_code == 200
    assert len(calls) == 1  # the request reused the preloaded pipeline


def test_preload_with_missing_models_still_answers_503(tmp_path, monkeypatch):
    monkeypatch.setenv("FINTWIN_VOICE_PRELOAD", "1")
    monkeypatch.setenv("FINTWIN_VOICE_MODEL_DIR", str(tmp_path / "no-models"))
    api = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'q.db'}"))
    h = {"Authorization": f"Bearer {api.post('/demo/session').json()['token']}"}
    assert post(api, h, encode_wav(utterance())).status_code == 503
    assert api.get("/profile", headers=h).status_code == 200


# ------------------------------------------------------------------ audio decoding

def test_decode_resamples_stereo_48k_to_mono_16k():
    stereo = np.stack([tone(1.0, 48_000), tone(1.0, 48_000)], axis=1).reshape(-1)
    utt = decode_wav(encode_wav(stereo, rate=48_000, channels=2))
    assert utt.source_rate == 48_000
    assert abs(len(utt.samples) - SR) <= 2
    assert utt.samples.dtype == np.float32


def test_decode_rejects_8bit_pcm():
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(SR)
        w.writeframes(b"\x80" * SR)
    with pytest.raises(AudioRejected) as exc:
        decode_wav(buf.getvalue())
    assert exc.value.code == "unsupported_format"
