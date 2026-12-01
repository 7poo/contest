"""Đo latency toàn pipeline bằng kịch bản tự động (model thật, không cần người nói).

"Người dùng" = câu trong kịch bản, tổng hợp bằng một giọng VieNeu khác, bơm vào mic ảo theo thời
gian thực (khung 32 ms) → VAD → STT → LLM → TTS → phát ảo. Có lượt CHEN NGANG khi bot đang nói.

    python -m voice_call.sim --n 4 --seed 1
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import threading
import time
from pathlib import Path

import numpy as np

from .audio_out import SimClockSink
from .config import Settings, load_dotenv
from .conversation import CallSession
from .personas import PERSONAS
from .stt import SR, resample

OPENERS = ["Tháng này con tiêu thế nào?", "Con tiết kiệm được bao nhiêu rồi?",
           "Con định mua cái điện thoại mới, được không?", "Thế lương về ngày nào?"]
COMEBACKS = ["Thì con kiếm được thì con tiêu, mẹ lo gì!", "Trà sữa là đầu tư cho sức khỏe tinh thần đấy ạ.",
             "Thế hồi xưa mẹ không ăn quà vặt à?", "Không đúng, tháng này con tiêu ít mà.",
             "Thôi thôi, nói ngắn thôi, con đang bận.", "Khoan, thế con còn tiêu được bao nhiêu nữa?"]


def trim(a: np.ndarray, thr: float = 0.02) -> np.ndarray:
    idx = np.flatnonzero(np.abs(a) > thr)
    return a[max(0, idx[0] - 320): idx[-1] + 320] if len(idx) else a


class VirtualMic:
    def __init__(self):
        self.lock = threading.Lock()
        self.frames: list[np.ndarray] = []
        self.end_t: float | None = None

    def say(self, audio: np.ndarray):
        a = np.concatenate([audio, np.zeros(512 - len(audio) % 512, np.float32)])
        with self.lock:
            self.frames += [a[i:i + 512] for i in range(0, len(a), 512)]
            self.end_t = None

    def run(self, sess: CallSession, stop: threading.Event):
        nxt = time.perf_counter()
        while not stop.is_set():
            with self.lock:
                f = self.frames.pop(0) if self.frames else np.zeros(512, np.float32)
                if not self.frames and self.end_t is None and f.any():
                    self.end_t = time.perf_counter() + 512 / SR
            sess.feed_audio(f)
            nxt += 512 / SR
            time.sleep(max(0.0, nxt - time.perf_counter()))


def run_one(c, seed: int, args) -> list[dict]:
    rng = random.Random(seed)
    persona = args.persona or rng.choice(list(PERSONAS))
    profile = rng.choice(c.profiles)
    sess = CallSession(tts=c.tts, llm=c.llm, stt=c.stt, vad=c.vad_factory(), persona=persona,
                       facts=c.facts.facts(profile), settings=c.settings, rng=rng)
    user_voice = next(v for v in ("Adam", "Ngọc Huyền") if v in c.tts.voices)
    lines = [rng.choice(OPENERS)] + rng.sample(COMEBACKS, 2)
    clips = [trim(resample(c.tts.render(t, user_voice), c.tts.sample_rate)) for t in lines]
    t0 = time.perf_counter()
    opening = sess.prepare_opening()
    prep_s = time.perf_counter() - t0
    sink, mic, stop = SimClockSink(sess.player), VirtualMic(), threading.Event()
    threading.Thread(target=mic.run, args=(sess, stop), daemon=True).start()
    print(f"\n▶ seed {seed} · {persona} · {profile} · mở đầu soạn sẵn {prep_s:.1f}s: {opening}")
    sess.start()
    for i, clip in enumerate(clips):
        # lượt 1: đợi bot nói xong; các lượt sau: 60% chen ngang sau 1–2,5 s bot nói
        barge = i > 0 and rng.random() < 0.6
        t_wait = time.perf_counter()
        if barge:
            time.sleep(rng.uniform(1.0, 2.5))
        else:
            while (sess.active is not None or sess.pending) and time.perf_counter() - t_wait < 30:
                time.sleep(0.02)
            time.sleep(0.5)
        n0 = len(sess.turns)
        mic.say(clip)
        print(f"   👤 {'(chen) ' if barge else ''}{lines[i]}")
        while len(sess.turns) == n0 and time.perf_counter() - t_wait < 30:
            time.sleep(0.02)
        if len(sess.turns) > n0:
            sess.turns[-1].t_user_end = mic.end_t or sess.turns[-1].t_user_end
    t_wait = time.perf_counter()
    while (sess.active is not None or sess.pending) and time.perf_counter() - t_wait < 30:
        time.sleep(0.05)
    stop.set()
    sink.close()
    sess.close()
    rows = []
    for t in sess.turns:
        s = t.summary()
        s.update(seed=seed, persona=persona, user=t.user_text, said=t.assistant_played or t.assistant_text)
        rows.append(s)
        if t.kind != "opening":
            print(f"   🤖 {s['said']}  ⏱ đầu={s['first_audio_ms']}ms nội dung={s['content_ms']}ms "
                  f"LLM={s['llm_ttft_ms']}ms{' ✋' if t.yielded else ''}")
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--persona")
    ap.add_argument("--out", help="ghi kết quả JSONL")
    a = ap.parse_args()
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    from .server import load_components
    c = load_components(Settings())
    rows = []
    for s in range(a.seed, a.seed + a.n):
        rows += run_one(c, s, a)
    speech = [r for r in rows if r["kind"] == "speech"]
    print(f"\nLLM {c.settings.llm_provider}/{c.settings.llm_model} · TTS {c.tts.engine} · "
          f"chờ im {c.settings.hard_silence_s}s · {c.settings.interjection_policy}")
    print("| Chỉ số | N | P50 | P95 |\n|---|---|---|---|")
    for k in ("wait_ms", "stt_ms", "llm_ttft_ms", "first_sentence_ms", "tts_ttfa_ms", "first_audio_ms",
              "content_ms"):
        v = sorted(r[k] for r in speech if r.get(k) is not None)
        if v:
            p95 = v[min(len(v) - 1, round(0.95 * (len(v) - 1)))]
            print(f"| {k} | {len(v)} | {round(statistics.median(v))} | {p95} |")
    if a.out:
        Path(a.out).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")


if __name__ == "__main__":
    main()
