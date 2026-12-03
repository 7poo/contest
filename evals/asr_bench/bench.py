# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "numpy>=1.26,<3",
#   "soundfile>=0.12",
#   "soxr>=0.3",
#   "jiwer>=3.0,<5",
#   "psutil>=5.9",
#   "sherpa-onnx>=1.12",
#   "faster-whisper>=1.1",
#   "huggingface_hub>=0.24",
#   "pyarrow>=15",
#   "sounddevice>=0.4",
#   "piper-tts>=1.3",
#   "scipy>=1.11",
#   "sentencepiece>=0.2",
# ]
# ///
"""Vietnamese ASR benchmark for FinTwin: accuracy, money parsing, robustness, speed, memory.

    uv run evals/asr_bench/bench.py models            # download all default engines
    uv run evals/asr_bench/bench.py fleurs --n 100    # FLEURS vi_vn test subset (CC-BY-4.0)
    uv run evals/asr_bench/bench.py record --speaker a  # read finance_prompts.csv into the mic
    uv run evals/asr_bench/bench.py run               # every engine x every dataset
    uv run evals/asr_bench/bench.py report            # Markdown + CSV for the latest run

See README.md for what each metric means.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import platform
import random
import subprocess
import sys
import time
import zlib
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
RESULTS = HERE / "results"
SR = 16000
sys.path.insert(0, str(HERE))
# The scorer is the production Vietnamese text module, so the benchmark measures what ships.
sys.path.insert(0, str(HERE.parents[1] / "services" / "api"))

from engines import ENGINES
from fintwin.voice import vi_text

FLEURS_URL = "https://huggingface.co/api/datasets/google/fleurs/parquet/vi_vn/test/0.parquet"


# ====================================================================== audio helpers

def load_audio(path: Path) -> np.ndarray:
    import soundfile as sf
    import soxr

    audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    if sr != SR:
        audio = soxr.resample(audio, sr, SR)
    return np.ascontiguousarray(audio, dtype=np.float32)


def add_noise(audio: np.ndarray, snr_db: float, seed: str) -> np.ndarray:
    """White Gaussian noise at a given SNR, seeded per utterance so every engine hears the same."""
    rng = np.random.default_rng(zlib.crc32(seed.encode()))
    power = float(np.mean(audio**2)) or 1e-8
    noise = rng.standard_normal(len(audio)).astype(np.float32)
    noise *= np.sqrt(power / (10 ** (snr_db / 10)))
    return np.clip(audio + noise, -1, 1).astype(np.float32)


def synthetic_items() -> list[dict]:
    """Inputs with no speech. Any text an engine emits here is a hallucination."""
    rng = np.random.default_rng(7)
    n = SR * 5
    hum = 0.01 * np.sin(2 * np.pi * 50 * np.arange(n) / SR)
    clips = {
        "silence_5s": np.zeros(n),
        "noise_-50dBFS_5s": rng.standard_normal(n) * 10 ** (-50 / 20),
        "noise_-30dBFS_5s": rng.standard_normal(n) * 10 ** (-30 / 20),
        "hum50hz_noise_5s": hum + rng.standard_normal(n) * 10 ** (-45 / 20),
    }
    return [
        {"set": "no_speech", "id": k, "text": "", "expected_vnd": "", "tag": "no_speech",
         "audio_array": v.astype(np.float32)}
        for k, v in clips.items()
    ]


def read_manifest(path: Path, set_name: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return [
        {"set": set_name, "id": r["id"], "text": r["text"],
         "expected_vnd": r.get("expected_vnd", ""), "tag": r.get("tag", ""),
         "audio": str(path.parent / r["audio"])}
        for r in rows
    ]


def discover_sets(selected: list[str] | None) -> dict[str, list[dict]]:
    sets: dict[str, list[dict]] = {}
    for manifest in sorted(DATA.glob("*/manifest.csv")):
        name = manifest.parent.name
        sets[name] = read_manifest(manifest, name)
    sets["no_speech"] = synthetic_items()
    if selected:
        sets = {k: v for k, v in sets.items() if any(k.startswith(s) for s in selected)}
    return sets


# ====================================================================== commands: data

def cmd_models(args) -> None:
    for name in args.engines:
        eng = ENGINES[name]
        print(f"[{name}]", flush=True)
        rev = eng.download()
        print(f"  ok {rev}  {eng.disk_mb()} MB")


def cmd_fleurs(args) -> None:
    import pyarrow.parquet as pq
    import soundfile as sf

    cache = DATA / "_cache" / "fleurs_vi_vn_test.parquet"
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        print("downloading FLEURS vi_vn test (~660 MB, one time) ...", flush=True)
        tmp = cache.with_suffix(".part")
        req = __import__("urllib.request").request
        with req.urlopen(req.Request(FLEURS_URL, headers={"User-Agent": "asr-bench"})) as r, \
                open(tmp, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        tmp.rename(cache)
    table = pq.read_table(cache, columns=["id", "raw_transcription", "audio"]).to_pylist()
    seen, uniq = set(), []
    for row in table:  # FLEURS repeats a sentence with several speakers; keep one each
        if row["raw_transcription"] not in seen:
            seen.add(row["raw_transcription"])
            uniq.append(row)
    random.Random(args.seed).shuffle(uniq)
    picked = uniq[: args.n]

    out = DATA / "fleurs_vi"
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "manifest.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "audio", "text", "expected_vnd", "tag"])
        for row in picked:
            audio, sr = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="float32")
            name = f"fleurs_{row['id']}.wav"
            sf.write(out / name, audio, sr, subtype="PCM_16")
            w.writerow([f"fleurs_{row['id']}", name, row["raw_transcription"], "", "general"])
    print(f"wrote {len(picked)} utterances to {out} (seed={args.seed})")
    if not args.keep_cache:
        cache.unlink()
        print("removed parquet cache (pass --keep-cache to keep it)")


TTS_VOICES = {  # sherpa-onnx tts-models release; (archive, speaker id)
    "vais1000": ("vits-piper-vi_VN-vais1000-medium", 0),
    "25hours": ("vits-piper-vi_VN-25hours_single-low", 0),
    "vivos-s3": ("vits-piper-vi_VN-vivos-x_low", 3),
    "vivos-s17": ("vits-piper-vi_VN-vivos-x_low", 17),
}


def cmd_tts(args) -> None:
    """Synthetic finance set. Useful for money-parsing regressions; NOT a substitute for humans."""
    import tarfile
    import urllib.request

    import soundfile as sf
    import soxr
    from piper import PiperVoice, SynthesisConfig

    with open(args.prompts, encoding="utf-8") as f:
        prompts = list(csv.DictReader(f))
    out = DATA / "finance_tts"
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for voice, (archive, sid) in TTS_VOICES.items():
        d = HERE / "models" / "tts" / archive
        if not d.exists():
            d.parent.mkdir(parents=True, exist_ok=True)
            url = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
                   f"{archive}.tar.bz2")
            tmp = d.parent / f"{archive}.tar.bz2"
            urllib.request.urlretrieve(url, tmp)
            with tarfile.open(tmp, "r:bz2") as tar:
                tar.extractall(d.parent, filter="data")
            tmp.unlink()
        tts = PiperVoice.load(str(next(d.glob("*.onnx"))))
        for i, p in enumerate(prompts):
            speed = (1.0, 1.15, 0.9)[i % 3]  # vary speaking rate a little
            cfg = SynthesisConfig(speaker_id=sid if tts.config.num_speakers > 1 else None,
                                  length_scale=1 / speed)
            chunks = list(tts.synthesize(p["text"], syn_config=cfg))
            audio = np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32)
            audio = soxr.resample(audio, chunks[0].sample_rate, SR).astype(np.float32)
            pad = np.zeros(int(0.3 * SR), np.float32)  # natural leading/trailing silence
            name = f"{p['id']}_{voice}.wav"
            sf.write(out / name, np.concatenate([pad, audio, pad]), SR, subtype="PCM_16")
            rows.append({"id": f"{p['id']}_{voice}", "audio": name, "text": p["text"],
                         "expected_vnd": p["expected_vnd"], "tag": p["tag"]})
        print(f"  {voice}: {len(prompts)} prompts", flush=True)
    with open(out / "manifest.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, ["id", "audio", "text", "expected_vnd", "tag"])
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} synthetic utterances to {out}")


def cmd_record(args) -> None:
    import sounddevice as sd
    import soundfile as sf

    with open(args.prompts, encoding="utf-8") as f:
        prompts = list(csv.DictReader(f))
    out = DATA / f"finance_{args.speaker}"
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / "manifest.csv"
    done: dict[str, dict] = {}
    if manifest.exists():
        with open(manifest, encoding="utf-8") as f:
            done = {r["id"]: r for r in csv.DictReader(f)}

    def save() -> None:
        with open(manifest, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, ["id", "audio", "text", "expected_vnd", "tag"])
            w.writeheader()
            for p in prompts:
                if p["id"] in done:
                    w.writerow(done[p["id"]])

    print(f"Recording to {out}. Mic: {sd.query_devices(kind='input')['name']}")
    print("Read each sentence naturally, as you would talk to the app.")
    print("Enter = start, Enter = stop, then Enter = keep / r = redo / s = skip / q = quit.\n")
    for p in prompts:
        if p["id"] in done and not args.redo:
            continue
        while True:
            print(f"[{p['id']}] {p['text']}")
            if input("  Enter to start > ").strip().lower() == "q":
                save()
                return
            chunks: list[np.ndarray] = []
            with sd.InputStream(samplerate=SR, channels=1, dtype="float32",
                                callback=lambda d, *_, buf=chunks: buf.append(d.copy())):
                input("  recording... Enter to stop > ")
            audio = np.concatenate(chunks)[:, 0] if chunks else np.zeros(0, np.float32)
            peak = float(np.abs(audio).max()) if len(audio) else 0.0
            print(f"  {len(audio) / SR:.1f}s, peak {peak:.2f}" + ("  (too quiet?)" if peak < 0.05
                                                               else ""))
            ans = input("  keep? [Enter/r/s/q] > ").strip().lower()
            if ans == "r":
                continue
            if ans in ("s", "q"):
                if ans == "q":
                    save()
                    return
                break
            name = f"{p['id']}.wav"
            sf.write(out / name, audio, SR, subtype="PCM_16")
            done[p["id"]] = {"id": p["id"], "audio": name, "text": p["text"],
                             "expected_vnd": p["expected_vnd"], "tag": p["tag"]}
            save()
            break
    save()
    print(f"done: {len(done)}/{len(prompts)} recorded")


# ====================================================================== commands: run

def peak_rss_mb() -> float:
    import psutil

    mi = psutil.Process().memory_info()
    peak = getattr(mi, "peak_wset", None)
    if peak is None:
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    return peak / 2**20


def cmd_worker(args) -> None:
    """One engine per process, so load time and peak RAM are not polluted by other engines."""
    eng = ENGINES[args.engine]
    sets = discover_sets(args.sets)
    conditions = args.conditions
    base_rss = peak_rss_mb()
    t0 = time.perf_counter()
    model = eng.load(args.threads)
    load_s = time.perf_counter() - t0
    model.transcribe(np.zeros(SR, dtype=np.float32))  # warm-up, not timed

    out = Path(args.out)
    with open(out, "w", encoding="utf-8") as f:
        for set_name, items in sets.items():
            items = items[: args.limit] if args.limit else items
            for cond in conditions:
                if set_name == "no_speech" and cond != "clean":
                    continue
                for it in items:
                    audio = it.get("audio_array")
                    if audio is None:
                        audio = load_audio(Path(it["audio"]))
                    if cond.startswith("snr"):
                        audio = add_noise(audio, float(cond[3:]), f"{it['set']}/{it['id']}")
                    t = time.perf_counter()
                    hyp = model.transcribe(audio)
                    proc = time.perf_counter() - t
                    rec = {k: it[k] for k in ("set", "id", "text", "expected_vnd", "tag")}
                    rec.update(cond=cond, dur=len(audio) / SR, proc_s=proc, hyp=hyp)
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    f.flush()
                print(f"  {args.engine}: {set_name}/{cond} done", flush=True)
    meta = {"engine": eng.name, "kind": eng.kind, "source": eng.source, "note": eng.note,
            "license": eng.license, "load_s": load_s, "peak_rss_mb": peak_rss_mb(),
            "base_rss_mb": base_rss, "disk_mb": eng.disk_mb(), "threads": args.threads}
    Path(str(out) + ".meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


def cmd_run(args) -> None:
    run_dir = RESULTS / datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True)
    import importlib.metadata as md

    versions = {p: _version(md, p) for p in ("sherpa-onnx", "faster-whisper", "ctranslate2",
                                              "onnxruntime", "jiwer")}
    sets = discover_sets(args.sets)
    info = {"started": datetime.now().isoformat(timespec="seconds"),
            "machine": platform.processor() or platform.machine(), "os": platform.platform(),
            "cpu_count": os.cpu_count(), "threads": args.threads, "conditions": args.conditions,
            "sets": {k: len(v[: args.limit] if args.limit else v) for k, v in sets.items()},
            "versions": versions, "engines": {}}
    for name in args.engines:
        info["engines"][name] = ENGINES[name].download()
    (run_dir / "run.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(f"run dir: {run_dir}\nsets: {info['sets']}")

    for name in args.engines:
        print(f"[{name}]", flush=True)
        cmd = [sys.executable, __file__, "_worker", "--engine", name,
               "--out", str(run_dir / f"{name}.jsonl"), "--threads", str(args.threads),
               "--conditions", *args.conditions]
        if args.sets:
            cmd += ["--sets", *args.sets]
        if args.limit:
            cmd += ["--limit", str(args.limit)]
        code = subprocess.call(cmd)
        if code:
            print(f"  !! {name} failed with exit code {code}; continuing", flush=True)
    write_report(run_dir)


def _version(md, pkg: str) -> str:
    try:
        return md.version(pkg)
    except md.PackageNotFoundError:
        return "-"


# ====================================================================== report

def _wer_counts(refs: list[str], hyps: list[str], chars: bool):
    import jiwer

    pairs = [(r, h) for r, h in zip(refs, hyps) if r]
    if not pairs:
        return None
    r, h = zip(*pairs)
    if chars:
        o = jiwer.process_characters(list(r), list(h))
    else:
        o = jiwer.process_words(list(r), list(h))
    return o


def corpus_rate(refs, hyps, chars=False) -> float | None:
    o = _wer_counts(refs, hyps, chars)
    if o is None:
        return None
    n = o.hits + o.substitutions + o.deletions
    return (o.substitutions + o.deletions + o.insertions) / n if n else None


def bootstrap_ci(refs, hyps, n_boot=500, seed=0) -> tuple[float, float] | None:
    import jiwer

    pairs = [(r, h) for r, h in zip(refs, hyps) if r]
    if len(pairs) < 10:
        return None
    per = []
    for r, h in pairs:
        o = jiwer.process_words(r, h if h else "")
        per.append((o.substitutions + o.deletions + o.insertions,
                    o.hits + o.substitutions + o.deletions))
    rng = random.Random(seed)
    stats = []
    for _ in range(n_boot):
        s = [per[rng.randrange(len(per))] for _ in per]
        stats.append(sum(e for e, _ in s) / max(1, sum(n for _, n in s)))
    stats.sort()
    return stats[int(0.025 * n_boot)], stats[int(0.975 * n_boot) - 1]


def pct(x: float | None, d: int = 1) -> str:
    return "-" if x is None else f"{100 * x:.{d}f}%"


def quantile(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


REFERENCE_TTS_VOICE = "vais1000"  # the medium-quality piper voice; others are low/x_low quality


def summarize(recs: list[dict]) -> list[dict]:
    # Synthetic sets also get one row per TTS voice: voice quality dominates their error rate.
    recs = recs + [
        {**r, "set": f"{r['set']}/{r['id'].rsplit('_', 1)[1]}"}
        for r in recs if r["set"] == "finance_tts" and "_" in r["id"]
    ]
    rows = []
    keys = sorted({(r["set"], r["cond"]) for r in recs})
    for set_name, cond in keys:
        g = [r for r in recs if r["set"] == set_name and r["cond"] == cond]
        refs = [vi_text.normalize_for_wer(r["text"]) for r in g]
        hyps = [vi_text.normalize_for_wer(r["hyp"]) for r in g]
        row = {"set": set_name, "cond": cond, "n": len(g),
               "audio_s": sum(r["dur"] for r in g), "proc_s": sum(r["proc_s"] for r in g),
               "p50_ms": 1000 * quantile([r["proc_s"] for r in g], 0.5),
               "p95_ms": 1000 * quantile([r["proc_s"] for r in g], 0.95)}
        row["rtf"] = row["proc_s"] / row["audio_s"] if row["audio_s"] else None
        if set_name == "no_speech":
            row["halluc_rate"] = sum(1 for h in hyps if h) / len(g)
            row["halluc_examples"] = [r["hyp"][:60] for r in g if r["hyp"].strip()][:2]
        else:
            row["wer"] = corpus_rate(refs, hyps)
            row["cer"] = corpus_rate(refs, hyps, chars=True)
            row["wer_ci"] = bootstrap_ci(refs, hyps)
            row["empty_rate"] = sum(1 for h in hyps if not h) / len(g)
        money = [r for r in g if r["tag"] in ("money", "ambiguous")]
        if money:
            ok = [vi_text.parse_amounts(r["hyp"]) == vi_text.parse_expected(r["expected_vnd"])
                  for r in money]
            row["money_acc"] = sum(ok) / len(money)
            row["money_n"] = len(money)
            row["money_fail"] = [r["id"] for r, k in zip(money, ok) if not k]
        intent = [r for r in g if r["tag"] == "intent"]
        if intent:
            row["spurious_amount_rate"] = sum(
                1 for r in intent if vi_text.parse_amounts(r["hyp"])) / len(intent)
        rows.append(row)
    return rows


def write_report(run_dir: Path) -> None:
    info = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    engines = []
    for name in info["engines"]:
        res, meta_p = run_dir / f"{name}.jsonl", run_dir / f"{name}.jsonl.meta.json"
        if not res.exists() or not meta_p.exists():
            engines.append({"name": name, "failed": True})
            continue
        recs = [json.loads(line) for line in res.read_text(encoding="utf-8").splitlines()]
        engines.append({"name": name, "meta": json.loads(meta_p.read_text(encoding="utf-8")),
                        "rows": summarize(recs), "recs": recs})

    L = [f"# Vietnamese ASR benchmark — {run_dir.name}", ""]
    L += [(f"Machine: {info['machine']} · {info['os']} · {info['cpu_count']} logical CPUs · "
           f"{info['threads']} threads per engine · CPU only."),
          f"Sets (N utterances): {info['sets']}. Conditions: {', '.join(info['conditions'])}.",
          f"Versions: {info['versions']}.", ""]

    def get(e, set_prefix, cond, key):
        for r in e.get("rows", []):
            if r["set"].startswith(set_prefix) and r["cond"] == cond and key in r:
                return r[key]
        return None

    ok = [e for e in engines if not e.get("failed")]
    fin_sets = sorted({r["set"] for e in ok for r in e["rows"] if r["set"].startswith("finance")})
    L += ["## Overview", "",
          ("| Engine | WER FLEURS clean | WER FLEURS SNR10 | WER finance | Money exact | "
           f"Money exact ({REFERENCE_TTS_VOICE}) | "
           "Hallucination (no speech) | RTF | P95 latency | Peak RAM | Disk |"),
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for e in sorted(ok, key=lambda e: get(e, "fleurs", "clean", "wer") or 9):
        m = e["meta"]
        fin = fin_sets[0] if fin_sets else "x"
        rtf = get(e, "fleurs", "clean", "rtf") or get(e, fin, "clean", "rtf")
        p95 = get(e, fin, "clean", "p95_ms") or get(e, "fleurs", "clean", "p95_ms")
        L.append(
            f"| {e['name']} | {pct(get(e, 'fleurs', 'clean', 'wer'))} "
            f"| {pct(get(e, 'fleurs', 'snr10', 'wer'))} "
            f"| {pct(get(e, 'finance', 'clean', 'wer'))} "
            f"| {pct(get(e, 'finance', 'clean', 'money_acc'), 0)} "
            f"| {pct(get(e, f'finance_tts/{REFERENCE_TTS_VOICE}', 'clean', 'money_acc'), 0)} "
            f"| {pct(get(e, 'no_speech', 'clean', 'halluc_rate'), 0)} "
            f"| {'-' if rtf is None else f'{rtf:.3f}'} "
            f"| {'-' if p95 is None else f'{p95:.0f} ms'} (short cmd) "
            f"| {m['peak_rss_mb']:.0f} MB | {m['disk_mb']:.0f} MB |")
    for e in engines:
        if e.get("failed"):
            L.append(f"| {e['name']} | FAILED — see console output | | | | | | | | | |")
    L += ["", ("Lower is better except Money exact. RTF = processing time / audio length "
               "(0.1 = 10x faster than real time). Peak RAM is the whole worker process. "
               "finance = synthetic TTS speech; the per-voice rows below show that the low-quality "
               f"voices dominate its errors, so `{REFERENCE_TTS_VOICE}` is the cleaner signal."), ""]

    L += ["## Detail per set and condition", "",
          ("| Engine | Set | Cond | N | WER (95% CI) | CER | Empty out | Money exact | "
           "Spurious amount | RTF | P50 | P95 |"), "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for e in ok:
        for r in e["rows"]:
            if r["set"] == "no_speech":
                continue
            ci = r.get("wer_ci")
            wer = pct(r.get("wer")) + (f" ({pct(ci[0])}–{pct(ci[1])})" if ci else "")
            money = (f"{pct(r['money_acc'], 0)} of {r['money_n']}" if "money_acc" in r else "-")
            L.append(f"| {e['name']} | {r['set']} | {r['cond']} | {r['n']} | {wer} "
                     f"| {pct(r.get('cer'))} | {pct(r.get('empty_rate'), 0)} | {money} "
                     f"| {pct(r.get('spurious_amount_rate'), 0)} | {r['rtf']:.3f} "
                     f"| {r['p50_ms']:.0f} ms | {r['p95_ms']:.0f} ms |")

    L += ["", "## No-speech inputs (hallucination)", ""]
    for e in ok:
        r = next((r for r in e["rows"] if r["set"] == "no_speech"), None)
        if r:
            ex = "; ".join(f"“{x}”" for x in r["halluc_examples"]) or "—"
            L.append(f"- **{e['name']}**: {pct(r['halluc_rate'], 0)} of {r['n']} clips "
                     f"produced text. Examples: {ex}")

    L += ["", "## Money failures (finance set, clean)", ""]
    for e in ok:
        for r in e["rows"]:
            if r["set"].startswith("finance") and r["cond"] == "clean" and r.get("money_fail"):
                fails = [x for x in e["recs"] if x["set"] == r["set"] and x["cond"] == "clean"
                         and x["id"] in r["money_fail"]]
                L.append(f"- **{e['name']}** ({r['set']}): " + "; ".join(
                    f"{x['id']} → “{x['hyp']}” parsed {vi_text.parse_amounts(x['hyp'])}"
                    for x in fails[:6]))

    L += ["", "## Engines", "", "| Engine | Source | Notes | License | Load |", "|---|---|---|---|---|"]
    for e in ok:
        m = e["meta"]
        L.append(f"| {e['name']} | {info['engines'][e['name']]} | {m['note']} | {m['license']} "
                 f"| {m['load_s']:.1f} s |")
    L += ["", ("Limitations: N is small; FLEURS is read news-style speech, not app commands; "
               "finance_tts is synthetic TTS speech; noise is synthetic white noise; one CPU; "
               "offline (non-streaming) decoding. Re-run on the target device before deciding."),
          ""]
    (run_dir / "report.md").write_text("\n".join(L), encoding="utf-8")

    with open(run_dir / "summary.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["engine", "set", "cond", "n", "wer", "cer", "money_acc", "halluc_rate",
                    "rtf", "p50_ms", "p95_ms", "peak_rss_mb", "disk_mb", "load_s"])
        for e in ok:
            m = e["meta"]
            for r in e["rows"]:
                w.writerow([e["name"], r["set"], r["cond"], r["n"], r.get("wer"), r.get("cer"),
                            r.get("money_acc"), r.get("halluc_rate"), r["rtf"], r["p50_ms"],
                            r["p95_ms"], round(m["peak_rss_mb"]), m["disk_mb"],
                            round(m["load_s"], 2)])
    print(f"report: {run_dir / 'report.md'}")


def cmd_report(args) -> None:
    runs = sorted(p for p in RESULTS.glob("*/run.json"))
    if not runs:
        sys.exit("no runs yet; use `run` first")
    run_dir = Path(args.run) if args.run else runs[-1].parent
    write_report(run_dir)
    print((run_dir / "report.md").read_text(encoding="utf-8"))


# ====================================================================== CLI

def main() -> None:
    default_engines = [n for n, e in ENGINES.items() if e.default]
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("models", help="download engines")
    s.add_argument("--engines", nargs="+", default=default_engines, choices=list(ENGINES))
    s.set_defaults(fn=cmd_models)

    s = sub.add_parser("fleurs", help="prepare a FLEURS vi_vn test subset")
    s.add_argument("--n", type=int, default=100)
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--keep-cache", action="store_true")
    s.set_defaults(fn=cmd_fleurs)

    s = sub.add_parser("tts", help="synthesize finance prompts with Vietnamese TTS voices")
    s.add_argument("--prompts", default=str(HERE / "finance_prompts.csv"))
    s.add_argument("--threads", type=int, default=4)
    s.set_defaults(fn=cmd_tts)

    s = sub.add_parser("record", help="record finance prompts from the microphone")
    s.add_argument("--speaker", required=True, help="short tag, e.g. a, b, phone1")
    s.add_argument("--prompts", default=str(HERE / "finance_prompts.csv"))
    s.add_argument("--redo", action="store_true", help="re-record prompts already done")
    s.set_defaults(fn=cmd_record)

    for name, fn in (("run", cmd_run), ("_worker", cmd_worker)):
        s = sub.add_parser(name)
        s.add_argument("--engines", nargs="+", default=default_engines, choices=list(ENGINES))
        s.add_argument("--engine", choices=list(ENGINES))
        s.add_argument("--sets", nargs="+", help="prefixes, e.g. fleurs finance no_speech")
        s.add_argument("--conditions", nargs="+", default=["clean", "snr10"],
                       help="clean and/or snrXX (white noise at XX dB)")
        s.add_argument("--threads", type=int, default=4)
        s.add_argument("--limit", type=int, help="first N utterances per set (smoke test)")
        s.add_argument("--out")
        s.set_defaults(fn=fn)

    s = sub.add_parser("report", help="rebuild report for the latest (or given) run")
    s.add_argument("--run")
    s.set_defaults(fn=cmd_report)

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
