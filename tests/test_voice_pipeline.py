"""Offline WAV benchmark pipeline. The live PCM routes are tested in test_voice_routes.py."""

import numpy as np
import pytest
from fintwin.voice.audio import MAX_BYTES, AudioRejected, decode_wav, encode_wav
from fintwin.voice.pipeline import VoiceInputPipeline
from fintwin.voice.stt import EnergyDetector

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



def test_silence_never_reaches_recognizer():
    rec = FakeRecognizer()
    silent = np.zeros(3 * SR, dtype=np.float32)
    result = VoiceInputPipeline(rec, EnergyDetector()).process(encode_wav(silent))
    assert result.transcript == ""
    assert result.needs_clarification == ["no_speech"]
    assert rec.calls == []


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("tôi mua máy hai năm triệu được không", "amount_ambiguous"),
        ("nạp điện thoại năm trăm", "amount_unit_missing"),
    ],
)
def test_parser_keeps_uncertain_amounts_out_of_candidates(text, reason):
    pipeline = VoiceInputPipeline(FakeRecognizer(text), EnergyDetector())
    result = pipeline.process(encode_wav(utterance()))
    assert result.amount_candidates_vnd == []
    assert reason in result.needs_clarification


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"bad audio", "unsupported_format"),
        (encode_wav(tone(0.1)), "too_short"),
        (encode_wav(tone(31.0)), "too_long"),
        (bytes(MAX_BYTES + 1), "too_large"),
    ],
    ids=["bad-header", "too-short", "too-long", "too-large"],
)
def test_wav_validation(data, code):
    with pytest.raises(AudioRejected) as exc:
        decode_wav(data)
    assert exc.value.code == code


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


def test_amount_heard_differently_on_re_decode_is_flagged_with_alternatives():
    # Babble can turn "hai mươi lăm" into "mười lăm" with no other sign; a re-decode at another
    # speed that disagrees must surface both readings instead of one confident wrong number.
    rec = SequenceRecognizer("mua điện thoại hai mươi lăm triệu", "mua điện thoại mười lăm triệu",
                             "mua điện thoại hai mươi lăm triệu")
    pipe = VoiceInputPipeline(rec, EnergyDetector(), amount_check=True)
    result = pipe.process(encode_wav(utterance()))
    assert result.amount_candidates_vnd == [25_000_000]
    assert result.amount_uncertain is True
    assert result.amount_alternatives_vnd == [15_000_000]
    assert "amount_uncertain" in result.needs_clarification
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
