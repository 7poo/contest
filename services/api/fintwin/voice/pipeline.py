"""Voice input pipeline: WAV bytes -> bounded audio -> speech check -> Vietnamese text -> amounts.

The output is untrusted input for the rest of the app (AGENTS.md). It never calls a financial tool
or writes anything; the caller shows the transcript to the user, who sends it on as a text turn.
Nothing here logs audio or transcript text.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

from . import vi_text
from .audio import TARGET_SR, decode_wav
from .stt import (
    EnergyDetector,
    SherpaTransducerRecognizer,
    SileroDetector,
    SpeechDetector,
    SpeechRecognizer,
    VoiceUnavailable,
)

PAD_S = 0.25  # context kept around detected speech so word edges are not clipped
MIN_SPEECH_S = 0.15
VAD_PEAK = 0.5  # VAD sees audio peak-normalised to this level ...
VAD_MAX_GAIN = 100.0  # ... but never boosted more than +40 dB (keeps line hiss from looking like speech)


def _vad_view(audio: np.ndarray) -> np.ndarray:
    """Silero misses quiet speech onsets (benchmark: -56 dBFS clips lost their first words).

    Only the detector sees the boosted copy; the recognizer still gets the original samples.
    """
    peak = float(np.abs(audio).max()) if audio.size else 0.0
    gain = min(VAD_PEAK / peak, VAD_MAX_GAIN) if peak > 0 else 1.0
    return audio * np.float32(gain)


SPLIT_GAP_S = 1.0  # a pause at least this long ...
SPLIT_QUIET_DB = 30.0  # ... and this much quieter than the speech is decoded around, not through


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) if x.size else 0.0


def _speech_groups(segments: list[tuple[int, int]], audio: np.ndarray) -> list[tuple[int, int]]:
    """Merge VAD segments into one span, except across a long, genuinely silent pause.

    The recognizer invents words inside long mid-sentence silences ("tôi muốn mua điện thoại …
    hai mươi lăm triệu" -> "... của anh hay mười lăm triệu"), so speech on each side of such a
    pause is decoded separately. A gap that still carries energy is kept: on phone-band or
    reverberant speech Silero misses weak words, and cutting there lost them (FLEURS 8 kHz
    WER 11.3% -> 14.6% when every >= 1 s gap was split). Measured with the quiet test: paused
    commands 115 -> 121/135 correct amounts; FLEURS clean/phone/reverb unchanged (±0.05 pt).
    """
    gap_min = int(SPLIT_GAP_S * TARGET_SR)
    speech = _rms(np.concatenate([audio[s:e] for s, e in segments]))
    quiet = speech * 10 ** (-SPLIT_QUIET_DB / 20)
    groups = [list(segments[0])]
    for start, end in segments[1:]:
        gap = audio[groups[-1][1] : start]
        if len(gap) >= gap_min and _rms(gap) <= quiet:
            groups.append([start, end])
        else:
            groups[-1][1] = end
    return [(s, e) for s, e in groups]


# Amount cross-check: decode again at 0.9x and 1.1x speed. The factors were fixed before measuring
# and not tuned. When a re-decode hears a different amount, the amount is flagged as uncertain and
# the other readings are offered. Dev set (finance TTS, 520 decodes): flags 35% of wrong amounts and
# 13% of right ones; on the clean voice 10/20 wrong vs 7/110 right. Denoisers (GTCRN, DPDFNet) and
# majority voting were measured and did not improve accuracy: see DECISIONS.md D13.
CHECK_STRETCH = ((10, 9), (10, 11))


@dataclass(frozen=True)
class VoiceInputResult:
    transcript: str
    speech_detected: bool
    amount_candidates_vnd: list[int] = field(default_factory=list)
    amount_ambiguous: bool = False
    amount_unit_missing: bool = False  # "năm trăm" with no nghìn/triệu/k: ask, do not guess
    amount_uncertain: bool = False  # a re-decode heard a different amount (CHECK_STRETCH)
    amount_alternatives_vnd: list[int] = field(default_factory=list)  # what the re-decodes heard
    audio_ms: int = 0
    speech_ms: int = 0
    processing_ms: int = 0
    engine: str = ""
    vad: str = ""

    @property
    def needs_clarification(self) -> list[str]:
        reasons = []
        if not self.speech_detected or not self.transcript:
            reasons.append("no_speech")
        if self.amount_ambiguous:
            reasons.append("amount_ambiguous")
        if self.amount_unit_missing:
            reasons.append("amount_unit_missing")
        if self.amount_uncertain:
            reasons.append("amount_uncertain")
        return reasons


class VoiceInputPipeline:
    def __init__(self, recognizer: SpeechRecognizer, detector: SpeechDetector | None = None,
                 amount_check: bool = False):
        self.recognizer = recognizer
        self.detector = detector or EnergyDetector()
        self.amount_check = amount_check

    def _decode(self, clips: list[np.ndarray], stretch: tuple[int, int] | None = None) -> str:
        texts = []
        for clip in clips:
            if stretch:
                clip = resample_poly(clip, *stretch).astype(np.float32)
            texts.append(self.recognizer.transcribe(np.ascontiguousarray(clip)))
        return " ".join(t for t in texts if t)

    def process(self, wav_bytes: bytes) -> VoiceInputResult:
        t0 = time.perf_counter()
        utt = decode_wav(wav_bytes)  # raises AudioRejected
        audio = utt.samples
        segments = self.detector.segments(_vad_view(audio))
        speech = sum(e - s for s, e in segments)
        base = {"audio_ms": round(1000 * utt.duration_s), "speech_ms": round(1000 * speech / TARGET_SR),
                "engine": self.recognizer.name, "vad": self.detector.name}
        if speech / TARGET_SR < MIN_SPEECH_S:
            # Skipping STT on silence is the main guard against invented text (see benchmark).
            return VoiceInputResult("", False, processing_ms=_ms(t0), **base)

        pad = int(PAD_S * TARGET_SR)
        clips = [audio[max(0, start - pad) : min(len(audio), end + pad)]
                 for start, end in _speech_groups(segments, audio)]
        text = self._decode(clips)
        amounts = vi_text.parse_amounts(text)
        heard = [a for a in amounts if isinstance(a, int)]
        # A tone slip next to a number ("sáu mươi bà ngàn") is read both ways at no decoding cost.
        alternatives = [a for a in vi_text.tone_slip_amounts(text) if a not in heard]
        uncertain = bool(alternatives)
        if self.amount_check and heard:
            for stretch in CHECK_STRETCH:
                other = [a for a in vi_text.parse_amounts(self._decode(clips, stretch)) if isinstance(a, int)]
                if other != heard:
                    uncertain = True
                    alternatives += [a for a in other if a not in heard and a not in alternatives]
        return VoiceInputResult(
            transcript=text,
            speech_detected=bool(text),
            amount_candidates_vnd=heard,
            amount_ambiguous=vi_text.AMBIG in amounts,
            amount_unit_missing=vi_text.unit_missing(text),
            amount_uncertain=uncertain,
            amount_alternatives_vnd=alternatives,
            processing_ms=_ms(t0),
            **base,
        )


def _ms(t0: float) -> int:
    return round(1000 * (time.perf_counter() - t0))


def pipeline_from_env() -> VoiceInputPipeline:
    """Build the default pipeline from ``FINTWIN_VOICE_MODEL_DIR`` (raises VoiceUnavailable)."""
    root = Path(os.environ.get("FINTWIN_VOICE_MODEL_DIR", "models/voice"))
    stt_dir = root / os.environ.get("FINTWIN_STT_MODEL", "sherpa-onnx-zipformer-vi-int8-2025-04-20")
    threads = int(os.environ.get("FINTWIN_STT_THREADS", "2"))
    recognizer = SherpaTransducerRecognizer(stt_dir, threads=threads)
    # Fail closed: the energy VAD lost 8% of utterances at SNR 10 in the benchmark, so it is only
    # used when asked for explicitly (FINTWIN_VOICE_VAD=energy), never as a silent fallback.
    detector: SpeechDetector
    if os.environ.get("FINTWIN_VOICE_VAD", "silero") == "energy":
        detector = EnergyDetector()
    else:
        detector = SileroDetector(root / "silero_vad.onnx")  # raises VoiceUnavailable if missing
    check = os.environ.get("FINTWIN_VOICE_AMOUNT_CHECK", "1").lower() not in ("0", "false", "off")
    return VoiceInputPipeline(recognizer, detector, amount_check=check)


__all__ = ["VoiceInputPipeline", "VoiceInputResult", "VoiceUnavailable", "pipeline_from_env"]
