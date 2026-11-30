"""Decode and bound an uploaded utterance before any model sees it.

Only uncompressed PCM WAV is accepted. The browser encodes 16 kHz mono PCM16 itself
(``services/web/src/voice/wav.ts``), which keeps the server free of ffmpeg/codec libraries and
makes the size/duration limits exact. Audio bytes are never written to disk or logged.
"""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass

import numpy as np
from scipy.signal import resample_poly

TARGET_SR = 16_000
MAX_SECONDS = 30.0
MIN_SECONDS = 0.2
MAX_BYTES = 6 * 1024 * 1024  # 30 s of 48 kHz stereo PCM16 is ~5.5 MB
ALLOWED_RATES = range(8_000, 48_001)


class AudioRejected(ValueError):
    """The upload is not a usable utterance; ``code`` is safe to return to the client."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Utterance:
    samples: np.ndarray  # float32 mono at TARGET_SR, range [-1, 1]
    source_rate: int

    @property
    def duration_s(self) -> float:
        return len(self.samples) / TARGET_SR


def decode_wav(data: bytes) -> Utterance:
    if len(data) > MAX_BYTES:
        raise AudioRejected("too_large", f"audio larger than {MAX_BYTES} bytes")
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise AudioRejected("unsupported_format", "expected a PCM WAV file")
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            channels, width, rate, frames = (
                w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            )
            if w.getcomptype() != "NONE" or width != 2:
                raise AudioRejected("unsupported_format", "expected 16-bit PCM WAV")
            if channels not in (1, 2):
                raise AudioRejected("unsupported_format", "expected mono or stereo audio")
            if rate not in ALLOWED_RATES:
                raise AudioRejected("unsupported_format", "sample rate must be 8-48 kHz")
            if frames / rate > MAX_SECONDS:
                raise AudioRejected("too_long", f"audio longer than {MAX_SECONDS:.0f} s")
            raw = w.readframes(frames)
    except (wave.Error, EOFError) as exc:
        raise AudioRejected("unsupported_format", "unreadable WAV data") from exc

    pcm = np.frombuffer(raw, dtype="<i2")
    if channels == 2:
        pcm = pcm[: len(pcm) // 2 * 2].reshape(-1, 2).mean(axis=1)
    samples = pcm.astype(np.float32) / 32768.0
    if rate != TARGET_SR:
        g = np.gcd(rate, TARGET_SR)
        samples = resample_poly(samples, TARGET_SR // g, rate // g).astype(np.float32)
    if len(samples) / TARGET_SR < MIN_SECONDS:
        raise AudioRejected("too_short", "audio shorter than 0.2 s")
    return Utterance(np.clip(samples, -1.0, 1.0), rate)


def encode_wav(samples: np.ndarray, rate: int = TARGET_SR, channels: int = 1) -> bytes:
    """PCM16 WAV bytes; used by tests and tooling (the browser has its own encoder)."""
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()
