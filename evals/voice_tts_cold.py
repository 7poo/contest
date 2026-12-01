"""Measure worker HTTP time to audible PCM across fresh VieNeu processes."""

import argparse
import json
import os
import secrets
import socket
import statistics
import subprocess
import sys
import time
from array import array
from contextlib import contextmanager
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


@contextmanager
def fresh_worker(engine: str):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    token = secrets.token_urlsafe(24)
    env = {
        **os.environ,
        "FINTWIN_VOICE_WORKER_TOKEN": token,
        "FINTWIN_VOICE_TTS_ENGINE": engine,
    }
    args = [
        sys.executable, "-m", "uvicorn", "voice_call.worker:app",
        "--host", "127.0.0.1", "--port", str(port), "--no-access-log",
    ]
    with subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as worker:
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and worker.poll() is None:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("worker_start_failed")
            yield port, token
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.wait(timeout=10)


def measure(engine: str) -> float:
    with fresh_worker(engine) as (port, token):
        request = Request(
            f"http://127.0.0.1:{port}/internal/voice/speech",
            data=json.dumps({"text": "Ngân sách hiện tại là hai triệu năm trăm nghìn đồng."}).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        opener = build_opener(ProxyHandler({}))
        pending = b""
        started = time.perf_counter()
        with opener.open(request, timeout=90) as response:
            if response.headers.get_content_type() != "application/octet-stream":
                raise RuntimeError("unexpected_media_type")
            first_audible = None
            while chunk := response.read1(4096):
                if first_audible is not None:
                    continue
                data = pending + chunk
                boundary = len(data) & ~1
                samples = array("h")
                samples.frombytes(data[:boundary])
                if sys.byteorder != "little":
                    samples.byteswap()
                pending = data[boundary:]
                if any(abs(sample) >= 328 for sample in samples):
                    first_audible = (time.perf_counter() - started) * 1000
            if first_audible is None:
                raise RuntimeError("no_audible_pcm")
            return round(first_audible, 1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("turbo-gpu", "turbo-fp32", "turbo-int8"), required=True)
    parser.add_argument("--runs", type=int, default=10)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")

    samples = []
    failures = []
    for _ in range(args.runs):
        try:
            samples.append(measure(args.engine))
        except (OSError, RuntimeError) as exc:
            failures.append(f"http_{exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__)
        print(json.dumps({"completed": len(samples) + len(failures), "ok": len(samples)}), flush=True)
    print(json.dumps({
        "engine": args.engine,
        "scope": "cached_weights_fresh_process",
        "requested": args.runs,
        "first_audible_ms": samples,
        "median_ms": statistics.median(samples) if samples else None,
        "max_ms": max(samples, default=None),
        "failures": failures,
    }), flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
