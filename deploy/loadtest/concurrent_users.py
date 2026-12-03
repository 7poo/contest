"""N simulated users at the same time against a running FinTwin deploy (stdlib only).

Each user opens its own demo session, sends the same short conversation, plays every
answer through /voice/speech (reads the full stream) and sends one recorded utterance to
/voice/transcribe. Prints per-endpoint status counts and latencies and checks the answers
of the `standard` profile against its fixture values.

    python deploy/loadtest/concurrent_users.py --base http://127.0.0.1:8010            # API directly
    python deploy/loadtest/concurrent_users.py --base https://<web>.up.railway.app/api # through nginx
    python deploy/loadtest/concurrent_users.py --users 5 --no-voice                    # chat only

Exit code 0 when every chat turn returned 200 with the expected numbers and no endpoint
returned a 5xx other than the voice 503s listed as known. Voice 429 ("busy") is reported,
not failed: the web app falls back to the browser voice in that case.
Uses synthetic demo data only; prints no tokens or audio.
"""

from __future__ import annotations

import argparse
import array
import json
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict

PROFILES = ["standard", "steady_salary", "variable_income", "tight_budget"]
# (question, digits expected in the answer for the `standard` profile, uses the LLM)
TURNS = [
    ("Tôi có thể chi bao nhiêu trước kỳ lương?", "12000000", False),
    ("Tổng chi tiêu thực tế tháng 10/2026 là bao nhiêu?", "18000000", False),
    (
        "Mình định mua con iPhone 25 củ trả thẳng hôm nay, tính tới cuối tháng sau xem sao",
        "25000000",
        True,
    ),
    ("Tra cứu: Tháng 10/2026 có bao nhiêu giao dịch?", "122", True),
]
TTS_RATE = 24_000  # /voice/speech returns PCM16 mono 24 kHz


class Client:
    def __init__(self, base: str, timeout: float):
        self.base, self.timeout = base.rstrip("/"), timeout

    def call(self, path, body=None, token=None, raw=None, stream=False):
        data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
        req = urllib.request.Request(
            self.base + path, data=data, method="POST" if data is not None else "GET"
        )
        req.add_header(
            "Content-Type", "application/octet-stream" if raw is not None else "application/json"
        )
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                if stream:
                    first = r.read(4096)
                    t_first = time.perf_counter() - t0
                    payload = first + r.read()
                    return r.status, payload, t_first, time.perf_counter() - t0
                payload = r.read()
                dt = time.perf_counter() - t0
                return r.status, json.loads(payload), dt, dt
        except urllib.error.HTTPError as e:
            e.read()
            dt = time.perf_counter() - t0
            return e.code, None, dt, dt
        except (urllib.error.URLError, TimeoutError, OSError):
            dt = time.perf_counter() - t0
            return 0, None, dt, dt


def to_16k(pcm24: bytes) -> bytes:
    """24 kHz PCM16 -> 16 kHz PCM16 by linear interpolation (good enough for a test utterance)."""
    src = array.array("h")
    src.frombytes(pcm24[: len(pcm24) - len(pcm24) % 2])
    out = array.array("h")
    n = len(src)
    pos = 0.0
    while pos < n - 1:
        i = int(pos)
        f = pos - i
        out.append(int(src[i] * (1 - f) + src[i + 1] * f))
        pos += 1.5
    return out.tobytes()


def digits(text: str) -> str:
    return re.sub(r"(?<=\d)[.,](?=\d{3}\b)", "", text or "")


class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.codes = defaultdict(Counter)
        self.lat = defaultdict(list)  # endpoint -> seconds (total, or first byte for speech)
        self.speech_total = []
        self.failures = []

    def add(self, endpoint, code, latency, total=None):
        with self.lock:
            self.codes[endpoint][code] += 1
            if code == 200:
                self.lat[endpoint].append(latency)
                if total is not None:
                    self.speech_total.append(total)

    def fail(self, msg):
        with self.lock:
            self.failures.append(msg)


def user(idx, client, args, stats, utterance, start_gate):
    profile = PROFILES[idx % len(PROFILES)]
    rng = random.Random(idx)
    start_gate.wait()
    time.sleep(rng.uniform(0, args.spread))
    code, s, dt, _ = client.call("/demo/session", {"profile_id": profile})
    stats.add("session", code, dt)
    if code != 200:
        stats.fail(f"user{idx}: /demo/session HTTP {code}")
        return
    token, snap = s["token"], s["snapshot_id"]
    if utterance and not args.no_voice:
        code, r, dt, _ = client.call("/voice/transcribe", token=token, raw=utterance)
        stats.add("transcribe", code, dt)
        if code == 200 and not (r or {}).get("transcript"):
            stats.fail(f"user{idx}: empty transcript")
    for rnd in range(args.rounds):
        for question, expected, _uses_llm in TURNS:
            code, r, dt, _ = client.call(
                "/agent/turns", {"input_text": question, "snapshot_id": snap}, token
            )
            stats.add("agent", code, dt)
            if code != 200:
                stats.fail(f"user{idx} ({profile}) '{question[:30]}…': agent HTTP {code}")
                continue
            text = r.get("assistant_text", "")
            if profile == "standard" and expected not in digits(text):
                stats.fail(
                    f"user{idx} (standard) '{question[:30]}…': expected {expected} in: {text[:120]}"
                )
            if not args.no_voice:
                code, pcm, first, total = client.call(
                    "/voice/speech",
                    {"turn_id": r["turn_id"], "snapshot_id": snap},
                    token,
                    stream=True,
                )
                stats.add("speech", code, first, total)
                if code == 200:
                    audio_s = len(pcm) / 2 / TTS_RATE
                    time.sleep(max(0.0, audio_s - total))  # the user listens until playback ends
            time.sleep(rng.uniform(*args.think))


def pct(values, q):
    if not values:
        return float("nan")
    values = sorted(values)
    return values[min(len(values) - 1, round(q * (len(values) - 1)))]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--base",
        default="http://127.0.0.1:8010",
        help="API base URL (…/api when going through nginx)",
    )
    ap.add_argument("--users", type=int, default=5)
    ap.add_argument(
        "--rounds", type=int, default=1, help="times each user repeats the conversation"
    )
    ap.add_argument(
        "--spread", type=float, default=1.0, help="users start within this many seconds"
    )
    ap.add_argument(
        "--think", type=float, nargs=2, default=(1.0, 3.0), help="pause between turns (min max s)"
    )
    ap.add_argument("--timeout", type=float, default=60.0)
    ap.add_argument(
        "--no-voice", action="store_true", help="skip /voice/transcribe and /voice/speech"
    )
    args = ap.parse_args()

    client = Client(args.base, args.timeout)
    code, _, _, _ = client.call("/health")
    if code != 200:
        sys.exit(f"{args.base}/health -> HTTP {code}")

    utterance = None
    if (
        not args.no_voice
    ):  # one real utterance for STT: the TTS of a known answer, resampled to 16 kHz
        _, s, _, _ = client.call("/demo/session", {"profile_id": "standard"})
        _, r, _, _ = client.call(
            "/agent/turns", {"input_text": TURNS[0][0], "snapshot_id": s["snapshot_id"]}, s["token"]
        )
        code, pcm, _, _ = client.call(
            "/voice/speech",
            {"turn_id": r["turn_id"], "snapshot_id": s["snapshot_id"]},
            s["token"],
            stream=True,
        )
        if code == 200:
            utterance = to_16k(pcm[: TTS_RATE * 2 * 8])  # first 8 s
        else:
            print(f"warning: no TTS for the STT sample (HTTP {code}); /voice/transcribe skipped")

    stats = Stats()
    gate = threading.Event()
    threads = [
        threading.Thread(target=user, args=(i, client, args, stats, utterance, gate))
        for i in range(args.users)
    ]
    for t in threads:
        t.start()
    t0 = time.perf_counter()
    gate.set()
    for t in threads:
        t.join()
    wall = time.perf_counter() - t0

    print(
        f"\n{args.users} users × {args.rounds} round(s) × {len(TURNS)} turns against {args.base} in {wall:.1f} s"
    )
    print(f"{'endpoint':<11} {'status counts':<28} {'p50':>7} {'p95':>7} {'max':>7}")
    for ep in ("session", "transcribe", "agent", "speech"):
        if ep not in stats.codes:
            continue
        lat = stats.lat[ep]
        label = ep + (" (1st byte)" if ep == "speech" else "")
        codes = ", ".join(f"{c}×{n}" for c, n in sorted(stats.codes[ep].items()))
        print(
            f"{label:<11} {codes:<28} {pct(lat, 0.5):>6.2f}s {pct(lat, 0.95):>6.2f}s {max(lat or [float('nan')]):>6.2f}s"
        )
    if stats.speech_total:
        print(
            f"{'speech total':<11} {'':<28} {pct(stats.speech_total, 0.5):>6.2f}s "
            f"{pct(stats.speech_total, 0.95):>6.2f}s {max(stats.speech_total):>6.2f}s"
        )

    hard = list(stats.failures)
    server_errors = [
        (ep, c, n)
        for ep, cs in stats.codes.items()
        for c, n in cs.items()
        if (c >= 500 or c == 0) and not (ep == "speech" and c == 503)
    ]
    busy = sum(stats.codes[ep][429] for ep in ("speech", "transcribe"))
    if stats.codes["speech"][503]:
        print(
            f"note: /voice/speech 503 × {stats.codes['speech'][503]} (worker unreachable or text it refuses, "
            "e.g. '18,000,000 VND'); the web reads those answers with the browser voice"
        )
    if busy:
        print(f"note: voice busy (429) × {busy}; the web falls back to the browser voice for those")
    for f in hard:
        print("FAIL:", f)
    for ep, c, n in server_errors:
        print(f"FAIL: {ep} HTTP {c} × {n}")
    ok = not hard and not server_errors
    print("RESULT:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
