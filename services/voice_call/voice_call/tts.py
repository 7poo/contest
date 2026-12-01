"""Nói: VieNeu-TTS v3 Turbo. GPU (PyTorch, chunk đầu ~115 ms, ~1,5 GB VRAM) hoặc CPU ONNX int8.

Một lock cho mỗi engine: VieNeu chỉ cho một phiên decode tại một thời điểm, và generator bị dừng
giữa chừng PHẢI được close() (nếu không lần gọi sau báo "decode session is active").
"""
from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import ClassVar

import numpy as np

from .text import prenormalize

ENGINES = {
    "turbo-gpu": {"mode": "v3turbo", "device": "cuda", "backend": "pytorch"},
    "turbo-int8": {"mode": "v3turbo", "backend": "onnx", "precision": "int8"},
    "turbo-fp32": {"mode": "v3turbo", "backend": "onnx", "precision": "fp32"},
}


def pick_engine(name: str = "auto") -> str:
    if name != "auto":
        return name
    try:
        import torch
        if torch.cuda.is_available():
            return "turbo-gpu"
    except ImportError:
        pass   # bản CPU không cài torch
    cpuinfo = Path("/proc/cpuinfo")
    flags = cpuinfo.read_text() if cpuinfo.exists() else ""
    return "turbo-int8" if ("avx512_vnni" in flags or "avx_vnni" in flags) else "turbo-fp32"


class VieneuTTS:
    def __init__(self, engine: str = "auto", threads: int = 6):
        from vieneu import Vieneu
        self.engine = pick_engine(engine)
        kw = dict(ENGINES[self.engine])
        if kw.get("device") != "cuda":
            kw["threads"] = threads
        self.tts = Vieneu(**kw)
        self.sample_rate = self.tts.sample_rate
        self.lock = threading.Lock()
        self.voices = [v for _, v in self.tts.list_preset_voices()]
        for _ in self.stream("Xin chào.", self.voices[0]):   # GPU: dựng CUDA graph (~1,4 s lần đầu)
            pass

    def voice_for(self, preferred: tuple[str, ...]) -> str:
        return next((v for v in preferred if v in self.voices), self.voices[0])

    def stream(self, text: str, voice: str, cancel=None) -> Iterator[np.ndarray]:
        with self.lock:
            gen = self.tts.infer_stream(prenormalize(text), voice=voice, apply_watermark=False)
            try:
                for ch in gen:
                    if cancel is not None and cancel.cancelled:
                        break
                    yield np.asarray(ch, np.float32)
            finally:
                gen.close()

    def synth_many(self, texts: list[str], voice: str) -> list[np.ndarray]:
        """Sinh trọn nhiều câu một lượt (GPU gộp batch, nhanh ~8× so với stream) — cho lời mở đầu
        soạn sẵn và câu đệm, những thứ không cần phát ngay khi đang sinh."""
        with self.lock:
            out = self.tts.infer_batch([prenormalize(t) for t in texts], voice=voice, apply_watermark=False)
        return [np.asarray(w, np.float32) for w in out]

    def render(self, text: str, voice: str) -> np.ndarray:
        """Sinh trọn một câu ngắn (câu chào/câu đệm), cắt lặng đầu/cuối để nối mượt."""
        wav = self.synth_many([text], voice)[0]
        idx = np.flatnonzero(np.abs(wav) > 0.01)
        if len(idx):
            m = int(0.03 * self.sample_rate)
            wav = wav[max(0, idx[0] - m): idx[-1] + 3 * m]
        return wav


class FakeTTS:
    """TTS giả cho test: ~60 ms audio mỗi ký tự, chia khối 80 ms."""

    sample_rate = 24_000
    engine = "fake"
    voices: ClassVar[list[str]] = ["Đoan Trang", "Minh Đức"]

    def __init__(self, ms_per_char: float = 60.0, delay_s: float = 0.0):
        self.ms_per_char, self.delay_s = ms_per_char, delay_s
        self.lock = threading.Lock()
        self.spoken: list[str] = []

    def voice_for(self, preferred) -> str:
        return self.voices[0]

    def stream(self, text: str, voice: str, cancel=None) -> Iterator[np.ndarray]:
        import time
        with self.lock:
            self.spoken.append(text)
            n = int(len(text) * self.ms_per_char / 1000 * self.sample_rate)
            block = int(0.08 * self.sample_rate)
            for i in range(0, n, block):
                if cancel is not None and cancel.cancelled:
                    break
                if self.delay_s:
                    time.sleep(self.delay_s)
                yield np.full(min(block, n - i), 0.1, np.float32)

    def render(self, text: str, voice: str) -> np.ndarray:
        return np.concatenate(list(self.stream(text, voice)) or [np.zeros(1, np.float32)])

    def synth_many(self, texts: list[str], voice: str) -> list[np.ndarray]:
        return [self.render(t, voice) for t in texts]
