"""Real-model checks for the voice pipeline. Skipped unless the voice extra and models are present:

    uv sync --frozen --extra dev --extra voice
    uv run --frozen --extra voice python -m fintwin.voice.fetch_models
    uv run --frozen --extra dev --extra voice python -m pytest -q tests/test_voice_engine.py
"""

import os
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("sherpa_onnx")
from fintwin.voice.audio import encode_wav
from fintwin.voice.pipeline import pipeline_from_env
from fintwin.voice.stt import SileroDetector

ROOT = Path(__file__).resolve().parents[1]
MODELS = Path(os.environ.get("FINTWIN_VOICE_MODEL_DIR", ROOT / "models" / "voice"))
SAMPLE = ROOT / "evals" / "asr_bench" / "data" / "finance_tts" / "F02_vais1000.wav"

pytestmark = pytest.mark.skipif(not (MODELS / "silero_vad.onnx").is_file(),
                                reason="voice models not downloaded")


@pytest.fixture(scope="module")
def pipeline():
    os.environ.setdefault("FINTWIN_VOICE_MODEL_DIR", str(MODELS))
    return pipeline_from_env()


def test_silero_finds_no_speech_in_noise():
    noise = (np.random.default_rng(0).standard_normal(16_000 * 3) * 0.003).astype(np.float32)
    assert SileroDetector(MODELS / "silero_vad.onnx").segments(noise) == []


def test_silence_returns_no_text(pipeline):
    result = pipeline.process(encode_wav(np.zeros(16_000 * 2, np.float32)))
    assert result.speech_detected is False
    assert result.transcript == ""


@pytest.mark.skipif(not SAMPLE.is_file(), reason="run evals/asr_bench/bench.py tts first")
def test_vietnamese_amount_end_to_end(pipeline):
    result = pipeline.process(SAMPLE.read_bytes())
    assert result.speech_detected
    assert "điện thoại" in result.transcript
    assert result.amount_candidates_vnd == [25_000_000]


def test_quiet_noise_through_pipeline_stays_silent(pipeline):
    # The VAD gain boost (+40 dB max) must not turn faint line hiss into "speech".
    hiss = (np.random.default_rng(1).standard_normal(16_000 * 3) * 0.0005).astype(np.float32)
    result = pipeline.process(encode_wav(hiss))
    assert result.transcript == ""


@pytest.mark.skipif(not SAMPLE.is_file(), reason="run evals/asr_bench/bench.py tts first")
def test_quiet_speech_keeps_its_first_words(pipeline):
    # Regression: Silero missed quiet speech (here -45 dB: "tôi mua điện thoại hai mươi lăm triệu" -> "ngay được không") until the VAD saw a normalised copy.
    from fintwin.voice.audio import decode_wav

    quiet = decode_wav(SAMPLE.read_bytes()).samples * np.float32(10 ** (-45 / 20))
    loud = pipeline.process(SAMPLE.read_bytes())
    result = pipeline.process(encode_wav(quiet))
    assert result.transcript == loud.transcript
    assert result.amount_candidates_vnd == [25_000_000]


def test_missing_vad_model_fails_closed(tmp_path, monkeypatch):
    # No silent downgrade to the energy VAD (it dropped 8% of noisy utterances in the benchmark).
    from fintwin.voice.stt import VoiceUnavailable

    stt = MODELS / "sherpa-onnx-zipformer-vi-int8-2025-04-20"
    monkeypatch.setenv("FINTWIN_VOICE_MODEL_DIR", str(tmp_path))
    monkeypatch.setenv("FINTWIN_STT_MODEL", str(stt.resolve()))  # absolute: tmp_path has no VAD file
    with pytest.raises(VoiceUnavailable):
        pipeline_from_env()
    monkeypatch.setenv("FINTWIN_VOICE_VAD", "energy")
    assert pipeline_from_env().detector.name == "energy"
