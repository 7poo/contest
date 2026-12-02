"""Vietnamese text-to-speech for the assistant's replies (optional engine).

Engine: a Piper VITS voice, ``vi_VN-vais1000-medium`` (dataset CC-BY-4.0), run by the
``piper-tts`` package. ``piper-tts`` is GPL-3.0-or-later, so it is NOT a project dependency:
it is imported only at runtime when installed (``scripts/run-local.ps1`` adds it with
``uv run --with piper-tts``). Without it the API answers 503 and the browser falls back to its
own speech voice or text only. Measured on the dev laptop: ~0.15 s to synthesise 2.5 s of
speech after a 0.6 s load (see evals/asr_bench/DECISIONS.md D14).

Replies are server-written text (never user text echoed back), and audio is not stored.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import numpy as np

from .audio import encode_wav

MODEL_FILE = "vi_VN-vais1000-medium.onnx"
MAX_CHARS = 600


class TtsUnavailable(RuntimeError):
    pass


class Speaker:
    def __init__(self, model_path: Path) -> None:
        try:
            from piper import PiperVoice
        except ImportError as exc:  # optional, GPL engine: see module docstring
            raise TtsUnavailable("piper-tts is not installed") from exc
        if not model_path.is_file() or not model_path.with_suffix(".onnx.json").is_file():
            raise TtsUnavailable(f"TTS model missing: {model_path.name}")
        self._voice = PiperVoice.load(str(model_path))
        self._lock = threading.Lock()  # one onnxruntime session; keep calls serial
        self.name = model_path.stem

    def speak(self, text: str) -> bytes:
        text = text.strip()[:MAX_CHARS]
        with self._lock:
            chunks = list(self._voice.synthesize(text))
        if not chunks:
            raise TtsUnavailable("nothing to say")
        audio = np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32)
        return encode_wav(audio, rate=chunks[0].sample_rate)


def speaker_from_env() -> Speaker:
    explicit = os.environ.get("FINTWIN_TTS_MODEL")
    if explicit:
        return Speaker(Path(explicit))
    base = Path(os.environ.get("FINTWIN_VOICE_MODEL_DIR", "models/voice"))
    return Speaker(base / "tts" / MODEL_FILE)
