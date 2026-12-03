"""Held-out check for the voice pipeline: data nobody tuned on.

Sentences and amounts are *generated* (``tests/spoken_vnd.py``, seed range never used in
development), spoken by voices the dev sets did not use, and mixed with noise types the dev sets
did not use (real human babble from FLEURS instead of TTS babble, pink noise, longer reverb,
pauses at random word boundaries). It runs ``VoiceInputPipeline.process`` — the code behind
``POST /voice/transcribe`` — and scores what matters for money:

* correct:      amount candidates == [spoken amount]
* asked:        the pipeline raised a clarification (ambiguous / unit missing / uncertain)
* silent wrong: wrong amount and no clarification -> the user can only catch it by reading

    uv run --frozen --extra dev --extra voice --with piper-tts --with soundfile \
        python evals/asr_bench/holdout.py [--n 240] [--seed 9000] [--variants default]

Writes results/holdout-<timestamp>.md and .json.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy.signal import butter, fftconvolve, resample_poly, sosfilt

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "services" / "api"), str(ROOT / "tests")]
os.environ.setdefault("FINTWIN_VOICE_MODEL_DIR", str(ROOT / "models" / "voice"))

from fintwin.voice.audio import decode_wav, encode_wav
from fintwin.voice.pipeline import pipeline_from_env
from spoken_vnd import money_sentence

SR = 16000
TTS = HERE / "models" / "tts"
# Dev sets used vais1000, 25hours and vivos speakers 3/17; these are new speakers.
VOICES = [("vivos", 30), ("vivos", 41), ("vivos", 52), ("vivos", 60), ("vais1000", None)]


class Voices:
    def __init__(self):
        from piper import PiperVoice

        self.models = {}
        for key, folder in (("vivos", "vits-piper-vi_VN-vivos-x_low"),
                            ("vais1000", "vits-piper-vi_VN-vais1000-medium")):
            self.models[key] = PiperVoice.load(str(next((TTS / folder).glob("*.onnx"))))

    def say(self, text: str, voice: tuple[str, int | None], speed: float = 1.0) -> np.ndarray:
        from piper import SynthesisConfig

        cfg = SynthesisConfig(length_scale=1 / speed, speaker_id=voice[1])
        chunks = list(self.models[voice[0]].synthesize(text, syn_config=cfg))
        audio = np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32)
        audio = resample_poly(audio, SR, chunks[0].sample_rate).astype(np.float32)
        return audio / (np.abs(audio).max() + 1e-9) * 0.5


def _mix(s: np.ndarray, n: np.ndarray, snr: float) -> np.ndarray:
    n = np.resize(n, len(s))
    ps, pn = np.mean(s**2), np.mean(n**2) + 1e-12
    return (s + n * np.sqrt(ps / (pn * 10 ** (snr / 10)))).astype(np.float32)


def _pink(n: int, rng: np.random.Generator) -> np.ndarray:
    spec = np.fft.rfft(rng.standard_normal(n))
    spec /= np.sqrt(np.maximum(np.arange(len(spec)), 1))
    return np.fft.irfft(spec, n).astype(np.float32)


def _reverb(x: np.ndarray, rt60: float, rng: np.random.Generator) -> np.ndarray:
    k = int(rt60 * SR)
    ir = rng.standard_normal(k) * np.exp(-6.9 * np.arange(k) / k)
    ir[0] = 1.0
    y = fftconvolve(x, ir)[: len(x)]
    return (y / (np.abs(y).max() + 1e-9) * np.abs(x).max()).astype(np.float32)


def _phone(x: np.ndarray) -> np.ndarray:
    sos = butter(4, [300, 3400], btype="band", fs=SR, output="sos")
    return resample_poly(sosfilt(sos, x), 1, 2).astype(np.float32)


def _human_crowd() -> np.ndarray:
    """6 real talkers from FLEURS clips the scenario suite does not use (CC-BY-4.0)."""
    d = HERE / "data" / "fleurs_vi"
    with open(d / "manifest.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))[-6:]
    clips = [decode_wav((d / r["audio"]).read_bytes()).samples for r in rows]
    return sum(np.resize(c / (np.sqrt(np.mean(c**2)) + 1e-9), 40 * SR) for c in clips)


CONDITIONS = ["sạch", "người thật nói chen SNR 5", "người thật nói chen SNR 0", "pink noise SNR 5",
              "vang RT60 0.8 s", "điện thoại 8 kHz", "ngắt 1.2 s ở chỗ ngẫu nhiên", "nói nhanh x1.25"]


def build(n: int, seed: int) -> list[dict]:
    rng, nrng = random.Random(seed), np.random.default_rng(seed)
    voices, crowd = Voices(), _human_crowd()
    items = []
    while len(items) < n:
        text, amount = money_sentence(rng)
        if any(ch.isdigit() for ch in text):
            continue  # TTS reads digit strings unpredictably; digits are covered by unit tests
        voice = rng.choice(VOICES)
        cond = CONDITIONS[len(items) % len(CONDITIONS)]
        rate = SR
        if cond == "nói nhanh x1.25":
            audio = voices.say(text, voice, 1.25)
        elif cond.startswith("ngắt"):
            words = text.split()
            cut = rng.randint(1, len(words) - 1) if len(words) > 1 else 1
            audio = np.concatenate([voices.say(" ".join(words[:cut]), voice), np.zeros(int(1.2 * SR), np.float32),
                                    voices.say(" ".join(words[cut:]), voice)])
        else:
            audio = voices.say(text, voice)
        pad = np.zeros(int(0.3 * SR), np.float32)
        audio = np.concatenate([pad, audio, pad])
        if cond.startswith("người thật"):
            off = rng.randint(0, 20 * SR)
            audio = _mix(audio, crowd[off:], 5 if "SNR 5" in cond else 0)
        elif cond == "pink noise SNR 5":
            audio = _mix(audio, _pink(len(audio), nrng), 5)
        elif cond.startswith("vang"):
            audio = _reverb(audio, 0.8, nrng)
        elif cond.startswith("điện thoại"):
            audio, rate = _phone(audio), 8000
        items.append({"text": text, "amount": amount, "voice": f"{voice[0]}{voice[1] or ''}", "cond": cond,
                      "wav": encode_wav(audio, rate=rate)})
    return items


def score(items: list[dict], pipeline) -> list[dict]:
    out = []
    for it in items:
        t = time.perf_counter()
        r = pipeline.process(it["wav"])
        ms = (time.perf_counter() - t) * 1000
        correct = r.amount_candidates_vnd == [it["amount"]]
        asked = bool(set(r.needs_clarification) - {"no_speech"}) or not r.speech_detected
        out.append({"text": it["text"], "amount": it["amount"], "voice": it["voice"], "cond": it["cond"],
                    "heard": r.transcript, "got": r.amount_candidates_vnd, "flags": r.needs_clarification,
                    "correct": correct, "asked": asked, "silent_wrong": not correct and not asked, "ms": ms})
    return out


def summary(rows: list[dict]) -> dict:
    n = len(rows)
    return {"n": n, "correct": sum(r["correct"] for r in rows) / n,
            "asked_when_right": sum(r["asked"] and r["correct"] for r in rows) / max(1, sum(r["correct"] for r in rows)),
            "caught_when_wrong": sum(r["asked"] and not r["correct"] for r in rows) / max(1, sum(not r["correct"] for r in rows)),
            "silent_wrong": sum(r["silent_wrong"] for r in rows) / n,
            "p50_ms": float(np.percentile([r["ms"] for r in rows], 50)),
            "p95_ms": float(np.percentile([r["ms"] for r in rows], 95))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=240)
    ap.add_argument("--seed", type=int, default=9000)
    ap.add_argument("--variants", default="default",
                    help="comma list of env presets, e.g. default,check=off (KEY=VALUE pairs joined by '+')")
    args = ap.parse_args()
    print(f"building {args.n} held-out clips (seed {args.seed}) ...", flush=True)
    items = build(args.n, args.seed)
    results = {}
    for variant in args.variants.split(","):
        saved = dict(os.environ)
        if variant != "default":
            for kv in variant.split("+"):
                k, v = kv.split("=", 1)
                os.environ[k] = v
        pipeline = pipeline_from_env()
        pipeline.process(items[0]["wav"])  # warm-up
        rows = score(items, pipeline)
        os.environ.clear()
        os.environ.update(saved)
        results[variant] = rows
        s = summary(rows)
        print(f"[{variant}] correct {s['correct']:.1%}  silent-wrong {s['silent_wrong']:.1%}  "
              f"caught {s['caught_when_wrong']:.0%} of wrong  asked {s['asked_when_right']:.1%} of right  "
              f"P50 {s['p50_ms']:.0f} ms P95 {s['p95_ms']:.0f} ms", flush=True)
    write_report(results, args)


def write_report(results: dict[str, list[dict]], args) -> None:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = HERE / "results" / f"holdout-{ts}"
    out.with_suffix(".json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"# Held-out voice check — {ts}", "",
             (f"{args.n} câu sinh ngẫu nhiên (seed {args.seed}), giọng vivos 30/41/52/60 + vais1000, "
             "nhiễu người thật (FLEURS) / pink / vang 0,8 s / 8 kHz / ngắt ngẫu nhiên / nói nhanh."),
             "**Sai im lặng** = số tiền sai mà pipeline không hỏi lại.", "",
             "| Biến thể | Đúng số tiền | Sai im lặng | Bắt được trong số sai | Hỏi thừa khi đúng | P50 | P95 |",
             "|---|---|---|---|---|---|---|"]
    for v, rows in results.items():
        s = summary(rows)
        lines.append(f"| {v} | {s['correct']:.1%} | {s['silent_wrong']:.1%} | {s['caught_when_wrong']:.0%} | "
                     f"{s['asked_when_right']:.1%} | {s['p50_ms']:.0f} ms | {s['p95_ms']:.0f} ms |")
    for v, rows in results.items():
        lines += ["", f"## {v} — theo điều kiện", "", "| Điều kiện | n | Đúng | Sai im lặng | Hỏi thừa |", "|---|---|---|---|---|"]
        for c in CONDITIONS:
            g = [r for r in rows if r["cond"] == c]
            if g:
                s = summary(g)
                lines.append(f"| {c} | {s['n']} | {s['correct']:.0%} | {s['silent_wrong']:.0%} | {s['asked_when_right']:.0%} |")
    out.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"-> {out.with_suffix('.md')}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
