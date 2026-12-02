"""Speech detection and Vietnamese speech-to-text engines behind two small protocols.

Engines are optional at runtime: ``sherpa-onnx`` is an extra (``uv sync --extra voice``) and the
model files are fetched separately (``python -m fintwin.voice.fetch_models``). When either is
missing the API answers 503 for voice and every other route keeps working.

Engine choice and its evidence: ``evals/asr_bench/DECISIONS.md``.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Protocol

import numpy as np

SR = 16_000


class VoiceUnavailable(RuntimeError):
    """STT/VAD cannot run here (extra not installed or model files missing)."""


class SpeechRecognizer(Protocol):
    name: str

    def transcribe(self, samples: np.ndarray) -> str: ...


class SpeechDetector(Protocol):
    name: str

    def segments(self, samples: np.ndarray) -> list[tuple[int, int]]:
        """Speech regions as (start, end) sample indices; empty when nobody spoke."""
        ...


# ------------------------------------------------------------------ speech detection

class EnergyDetector:
    """Dependency-free fallback: frames above an adaptive RMS floor, merged and debounced."""

    name = "energy"

    def __init__(self, frame_ms: int = 30, min_speech_ms: int = 150, abs_floor_db: float = -45.0):
        self.frame = SR * frame_ms // 1000
        self.min_frames = max(1, min_speech_ms // frame_ms)
        self.abs_floor = 10 ** (abs_floor_db / 20)

    def segments(self, samples: np.ndarray) -> list[tuple[int, int]]:
        n = len(samples) // self.frame
        if n == 0:
            return []
        frames = samples[: n * self.frame].reshape(n, self.frame)
        rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1))
        noise = float(np.percentile(rms, 10))
        active = rms > max(self.abs_floor, noise * 3.0)
        out: list[tuple[int, int]] = []
        start = None
        for i, on in enumerate([*active, False]):
            if on and start is None:
                start = i
            elif not on and start is not None:
                if i - start >= self.min_frames:
                    out.append((start * self.frame, i * self.frame))
                start = None
        return out


class SileroDetector:
    """Silero VAD through sherpa-onnx (MIT model, ~2 MB, CPU)."""

    name = "silero"

    def __init__(self, model_path: Path, threshold: float = 0.5):
        try:
            import sherpa_onnx
        except ImportError as exc:  # pragma: no cover - depends on the optional extra
            raise VoiceUnavailable("sherpa-onnx is not installed (uv sync --extra voice)") from exc
        if not model_path.is_file():
            raise VoiceUnavailable(f"VAD model not found: {model_path}")
        self._sherpa = sherpa_onnx
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(model_path)
        cfg.silero_vad.threshold = threshold
        cfg.silero_vad.min_silence_duration = 0.25
        cfg.silero_vad.min_speech_duration = 0.15
        cfg.silero_vad.window_size = 512
        cfg.sample_rate = SR
        cfg.num_threads = 1
        self._cfg = cfg

    def segments(self, samples: np.ndarray) -> list[tuple[int, int]]:
        # A detector instance is cheap; one per call keeps this thread-safe.
        vad = self._sherpa.VoiceActivityDetector(self._cfg, buffer_size_in_seconds=60)
        win = self._cfg.silero_vad.window_size
        padded = np.concatenate([samples, np.zeros(win - len(samples) % win, np.float32)])
        out: list[tuple[int, int]] = []
        for i in range(0, len(padded), win):
            vad.accept_waveform(padded[i : i + win])
            while not vad.empty():
                seg = vad.front
                out.append((seg.start, seg.start + len(seg.samples)))
                vad.pop()
        vad.flush()
        while not vad.empty():
            seg = vad.front
            out.append((seg.start, seg.start + len(seg.samples)))
            vad.pop()
        return out


# ------------------------------------------------------------------ recognizers

def _pick(files: list[Path], prefix: str) -> Path:
    cands = [p for p in files if p.name.startswith(prefix)]
    int8 = [p for p in cands if ".int8." in p.name]
    chosen = int8 or cands
    if not chosen:
        raise VoiceUnavailable(f"{prefix}*.onnx missing")
    return chosen[0]


class SherpaTransducerRecognizer:
    """Offline Zipformer transducer (e.g. sherpa-onnx-zipformer-vi-int8-2025-04-20)."""

    def __init__(self, model_dir: Path, threads: int = 2):
        try:
            import sherpa_onnx
        except ImportError as exc:  # pragma: no cover - depends on the optional extra
            raise VoiceUnavailable("sherpa-onnx is not installed (uv sync --extra voice)") from exc
        files = sorted(model_dir.glob("*.onnx"))
        tokens = model_dir / "tokens.txt"
        if not files or not tokens.is_file():
            raise VoiceUnavailable(f"STT model not found in {model_dir}")
        self.name = f"sherpa:{model_dir.name}"
        self._rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(_pick(files, "encoder")), decoder=str(_pick(files, "decoder")),
            joiner=str(_pick(files, "joiner")), tokens=str(tokens), num_threads=threads,
            sample_rate=SR, feature_dim=80, decoding_method="greedy_search",
        )
        self._lock = threading.Lock()  # one decode at a time; CPU-bound anyway

    def transcribe(self, samples: np.ndarray) -> str:
        with self._lock:
            stream = self._rec.create_stream()
            stream.accept_waveform(SR, samples)
            self._rec.decode_stream(stream)
            text = stream.result.text
        return text.replace("▁", " ").strip().lower()
