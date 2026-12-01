"""Nghe: lọc ù điện + Silero VAD + Zipformer-vi (sherpa-onnx, CPU).

Đo trên i5-11400H: Zipformer int8 ~45 ms/câu 2 s (4 thread); chạy CPU để GPU dành cho TTS
(STT + TTS cùng GPU 4 GB làm TTS chậm ~8 lần — xem docs/voice-call.md).
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SR = 16_000


class ZipformerSTT:
    def __init__(self, model_dir: Path, threads: int = 4):
        import sherpa_onnx

        d = Path(model_dir)
        model_paths = {
            "encoder": d / "encoder-epoch-12-avg-8.int8.onnx",
            "decoder": d / "decoder-epoch-12-avg-8.onnx",
            "joiner": d / "joiner-epoch-12-avg-8.int8.onnx",
            "tokens": d / "tokens.txt",
        }
        # Sherpa's native constructor can exit the process on an absent model.
        for path in model_paths.values():
            if not path.is_file():
                raise FileNotFoundError(path)
        self.rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            num_threads=threads, sample_rate=SR, feature_dim=80, decoding_method="greedy_search",
            **{key: str(path) for key, path in model_paths.items()},
        )
        self.transcribe(np.zeros(SR // 2, np.float32))   # warm-up

    def transcribe(self, audio16k: np.ndarray) -> str:
        s = self.rec.create_stream()
        s.accept_waveform(SR, audio16k)
        self.rec.decode_stream(s)
        return s.result.text.strip().lower()


class HighPass:
    """Cắt < 100 Hz (ù điện 50/100 Hz làm VAD/STT kém trên micro laptop)."""

    def __init__(self, cutoff: float = 100.0):
        from scipy.signal import butter, sosfilt, sosfilt_zi
        self.sos = butter(2, cutoff, btype="highpass", fs=SR, output="sos")
        self.zi = sosfilt_zi(self.sos) * 0.0
        self._f = sosfilt

    def __call__(self, frame: np.ndarray) -> np.ndarray:
        y, self.zi = self._f(self.sos, frame, zi=self.zi)
        return y.astype(np.float32)


@dataclass
class VadEvent:
    kind: str                  # "start" | "end"
    t: float
    audio: np.ndarray | None = None


class Vad:
    """Silero VAD; `end` sau `min_silence` giây im lặng. Thêm pre-roll để STT không mất âm tiết đầu."""

    def __init__(self, model_path: Path, min_silence: float = 0.35, threshold: float = 0.5,
                 min_speech: float = 0.2, preroll: float = 0.3):
        import sherpa_onnx
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(model_path)
        cfg.silero_vad.threshold = threshold
        cfg.silero_vad.min_silence_duration = min_silence
        cfg.silero_vad.min_speech_duration = min_speech
        cfg.silero_vad.window_size = 512
        cfg.sample_rate = SR
        self.vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=30)
        self.win, self.preroll = 512, int(preroll * SR)
        self.buf = np.zeros(0, np.float32)
        self.hist = np.zeros(0, np.float32)
        self.fed = 0
        self.in_speech = False

    def feed(self, chunk: np.ndarray) -> list[VadEvent]:
        ev: list[VadEvent] = []
        self.buf = np.concatenate([self.buf, chunk.astype(np.float32)])
        while len(self.buf) >= self.win:
            frame, self.buf = self.buf[:self.win], self.buf[self.win:]
            self.vad.accept_waveform(frame)
            self.hist = np.concatenate([self.hist, frame])[-(SR * 30):]
            self.fed += self.win
            if self.vad.is_speech_detected() and not self.in_speech:
                self.in_speech = True
                ev.append(VadEvent("start", time.perf_counter()))
            while not self.vad.empty():
                front = self.vad.front
                seg = np.array(front.samples, dtype=np.float32)
                base = self.fed - len(self.hist)
                a, b = max(base, front.start - self.preroll), front.start
                if b > a:
                    seg = np.concatenate([self.hist[a - base:b - base], seg])
                self.vad.pop()
                self.in_speech = False
                ev.append(VadEvent("end", time.perf_counter(), seg))
        return ev

    def reset(self):
        self.vad.reset()
        self.buf = np.zeros(0, np.float32)
        self.hist = np.zeros(0, np.float32)
        self.fed = 0
        self.in_speech = False


def resample(x: np.ndarray, sr_in: int, sr_out: int = SR) -> np.ndarray:
    if sr_in == sr_out:
        return x.astype(np.float32)
    import soxr
    return soxr.resample(x, sr_in, sr_out).astype(np.float32)
