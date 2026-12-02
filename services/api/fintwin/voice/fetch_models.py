"""Download the voice models into ``FINTWIN_VOICE_MODEL_DIR`` (default ``models/voice``).

    uv run --frozen --extra voice python -m fintwin.voice.fetch_models [--tts]

Weights are not committed (size, and the repo must not carry third-party binaries). Both files
are Apache-2.0 / MIT; see ``evals/asr_bench/DECISIONS.md`` for why these and not others.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import tarfile
import urllib.request
from pathlib import Path

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
STT_ARCHIVE = "sherpa-onnx-zipformer-vi-int8-2025-04-20"
VAD_FILE = "silero_vad.onnx"
# Optional spoken replies (POST /agent/speak): Piper voice, dataset CC-BY-4.0. The engine that runs
# it (piper-tts) is GPL and is not a project dependency; see fintwin/voice/tts.py.
TTS_ARCHIVE = "vits-piper-vi_VN-vais1000-medium"
TTS_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"


def _download(url: str, dest: Path) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "fintwin-fetch-models"})
    with urllib.request.urlopen(req) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    tmp.replace(dest)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dest", default=os.environ.get("FINTWIN_VOICE_MODEL_DIR", "models/voice"))
    p.add_argument("--stt", default=STT_ARCHIVE, help="sherpa-onnx asr-models archive name")
    p.add_argument("--tts", action="store_true", help="also fetch the Vietnamese reply voice")
    args = p.parse_args()
    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)

    if not (dest / args.stt).is_dir():
        archive = dest / f"{args.stt}.tar.bz2"
        print(f"downloading {args.stt} ...", flush=True)
        _download(f"{BASE}{args.stt}.tar.bz2", archive)
        with tarfile.open(archive, "r:bz2") as tar:
            tar.extractall(dest, filter="data")
        archive.unlink()
        for extra in (dest / args.stt / "test_wavs",):
            if extra.is_dir():
                for f in extra.iterdir():
                    f.unlink()
                extra.rmdir()
    vad = dest / VAD_FILE
    if not vad.is_file():
        print(f"downloading {VAD_FILE} ...", flush=True)
        _download(BASE + VAD_FILE, vad)
    if args.tts:
        tts_dir = dest / "tts"
        tts_dir.mkdir(exist_ok=True)
        wanted = ("vi_VN-vais1000-medium.onnx", "vi_VN-vais1000-medium.onnx.json")
        if not all((tts_dir / w).is_file() for w in wanted):
            archive = dest / f"{TTS_ARCHIVE}.tar.bz2"
            print(f"downloading {TTS_ARCHIVE} ...", flush=True)
            _download(f"{TTS_URL}{TTS_ARCHIVE}.tar.bz2", archive)
            with tarfile.open(archive, "r:bz2") as tar:
                for member in tar.getmembers():
                    name = Path(member.name).name
                    if member.isfile() and name in wanted:
                        member.name = name
                        tar.extract(member, tts_dir, filter="data")
            archive.unlink()
    for f in sorted(dest.rglob("*")):
        if f.is_file() and f.suffix in (".onnx", ".txt"):
            print(f"{f.relative_to(dest)}  {f.stat().st_size // 1024} KiB  sha256={_sha256(f)[:16]}")


if __name__ == "__main__":
    main()
