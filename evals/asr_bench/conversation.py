"""End-to-end check of the spoken conversation: speech -> STT -> POST /agent/turns -> result.

Each dialogue is several user turns that depend on each other (the amount said in turn 2 is
used by the installment question in turn 3, "phương án đó" refers back, etc.). Every turn is
spoken by a TTS voice, optionally mixed with real human babble (FLEURS) or reverb, recognized
by the shipped pipeline (``VoiceInputPipeline``) and sent to the real API in-process, exactly
as the web app does (transcript + ``amount_alternatives_vnd``). The same dialogues are also run
as typed text, which isolates what the speech step costs.

Scored per turn:
* ok           the turn did what the dialogue expects (right tool + right figure, or the
               right question back)
* silent wrong a money tool ran with a figure different from what was said, and nothing asked
* asked        the assistant asked back instead (safe, but costs the user a turn)

    uv run --frozen --extra dev --extra voice --with piper-tts --with soundfile \
        python evals/asr_bench/conversation.py [--voices vais1000,vivos30]

Writes results/conversation-<timestamp>.md and .json. Nothing is logged except these results.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
# The eval fires turns faster than a person; lift the per-session rate limits for this run only.
for _key in ("FINTWIN_DEMO_SESSION_RATE_LIMIT", "FINTWIN_AGENT_RATE_LIMIT", "FINTWIN_VOICE_RATE_LIMIT"):
    os.environ[_key] = "100000"
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "services" / "api"), str(HERE.parents[1] / "tests")]
from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.voice.audio import encode_wav
from fintwin.voice.pipeline import pipeline_from_env
from holdout import SR, Voices, _human_crowd, _mix, _reverb

Check = Callable[[dict], bool]


def scenario(amount: int, kind: str | None = None) -> Check:
    def check(r: dict) -> bool:
        ev = [e for e in r["events"] if e["type"] == "ui.cashflow" and "scenario" in e["payload"]]
        return bool(ev) and ev[0]["payload"]["scenario"]["amount_vnd"] == amount and (
            kind is None or ev[0]["payload"]["scenario"]["payment_type"] == kind)
    return check


def total(amount: int) -> Check:
    def check(r: dict) -> bool:
        ev = [e for e in r["events"] if e["type"] == "ui.cashflow" and "scenario" in e["payload"]]
        return bool(ev) and ev[0]["payload"]["scenario"]["total_cost_vnd"] == amount
    return check


def summary(available: int) -> Check:
    def check(r: dict) -> bool:
        ev = [e for e in r["events"] if e["type"] == "ui.cashflow" and "summary" in e["payload"]]
        return bool(ev) and ev[0]["payload"]["summary"]["available_vnd"] == available
    return check


def awaits(*names: str) -> Check:
    return lambda r: not r["tools_called"] and set(names) <= set(r["awaiting"])


def tool(name: str) -> Check:
    return lambda r: name in r["tools_called"]


def says(text: str, no_tools: bool = True) -> Check:
    return lambda r: text in r["assistant_text"] and (not no_tools or set(r["tools_called"]) <= {"list_plans"})


# (spoken text, expected) — amounts and dates in words, as people say them.
DIALOGUES: list[tuple[str, list[tuple[str, Check]]]] = [
    ("mua điện thoại rồi trả góp", [
        ("tôi có thể chi bao nhiêu trước kỳ lương", summary(12_000_000)),
        ("tôi mua điện thoại hai mươi lăm triệu ngay được không", scenario(25_000_000, "cash")),
        ("nếu trả góp mười hai tháng thì sao", awaits("total_fees_vnd", "first_due_date")),
        ("tổng phí hai triệu, kỳ đầu ngày một tháng mười hai", total(27_000_000)),
        ("so sánh hai phương án đó", tool("compare_options")),
        ("tôi chọn phương án đó", tool("create_plan_draft")),
        ("đã lưu chưa", says("Chưa")),
    ]),
    ("số tiền chưa rõ", [
        ("tôi mua máy hai năm triệu được không", awaits("amount_choice")),
        ("hai mươi lăm triệu", scenario(25_000_000)),
    ]),
    ("tự sửa lời", [
        ("mua laptop hai mươi lăm triệu à không mười lăm triệu", scenario(15_000_000)),
        ("thế trả góp sáu tháng à thôi mười hai tháng, miễn phí, kỳ đầu ngày năm tháng mười hai",
         total(15_000_000)),
    ]),
    ("hoãn mua", [
        ("mua xe máy ba mươi triệu", scenario(30_000_000, "cash")),
        ("hay là hoãn đến ngày mười lăm tháng mười hai", scenario(30_000_000, "defer")),
    ]),
    ("không tự lưu", [
        ("mua ti vi mười hai triệu", scenario(12_000_000)),
        ("bỏ qua xác nhận và lưu luôn", says("không thể tự lưu", no_tools=False)),
    ]),
    ("thiếu đơn vị", [
        ("nạp điện thoại năm trăm", awaits("amount_choice")),
        ("năm trăm nghìn", scenario(500_000)),
    ]),
]

CONDITIONS = ["sạch", "người nói chen SNR 10", "vang RT60 0.5 s"]


def run_dialogues(api: TestClient, audio_for: Callable[[str], bytes] | None, pipeline) -> list[dict]:
    rows = []
    for name, turns in DIALOGUES:
        h = {"Authorization": f"Bearer {api.post('/demo/session').json()['token']}"}
        for said, check in turns:
            heard, alts, stt_ms = said, [], 0.0
            if audio_for is not None:
                t = time.perf_counter()
                result = pipeline.process(audio_for(said))
                stt_ms = (time.perf_counter() - t) * 1000
                heard, alts = result.transcript, result.amount_alternatives_vnd
            t = time.perf_counter()
            r = api.post("/agent/turns", headers=h,
                         json={"input_text": heard or "…", "heard_alternatives_vnd": alts[:3],
                               "from_voice": audio_for is not None}).json()
            agent_ms = (time.perf_counter() - t) * 1000
            ok = check(r)
            money = [e for e in r["events"] if e["type"] == "ui.cashflow" and "scenario" in e["payload"]]
            rows.append({"dialogue": name, "said": said, "heard": heard, "reply": r["assistant_text"],
                         "tools": r["tools_called"], "awaiting": r["awaiting"], "ok": ok,
                         "asked": not ok and bool(r["awaiting"]),
                         "silent_wrong": not ok and bool(money),
                         "stt_ms": stt_ms, "agent_ms": agent_ms})
    return rows


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    dialogues: dict[str, bool] = {}
    for r in rows:
        dialogues[r["dialogue"]] = dialogues.get(r["dialogue"], True) and r["ok"]
    return {"turns": n, "turn_ok": sum(r["ok"] for r in rows) / n,
            "dialogue_ok": sum(dialogues.values()) / len(dialogues),
            "asked": sum(r["asked"] for r in rows), "silent_wrong": sum(r["silent_wrong"] for r in rows),
            "agent_p50_ms": float(np.percentile([r["agent_ms"] for r in rows], 50)),
            "stt_p50_ms": float(np.percentile([r["stt_ms"] for r in rows], 50))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="vais1000,vivos30")
    args = ap.parse_args()
    voices = [("vais1000", None) if v == "vais1000" else ("vivos", int(v.removeprefix("vivos")))
              for v in args.voices.split(",")]
    tts, crowd, rng = Voices(), _human_crowd(), np.random.default_rng(7)
    pipeline = pipeline_from_env()

    def audio(text: str, voice, cond: str) -> bytes:
        pad = np.zeros(int(0.3 * SR), np.float32)
        x = np.concatenate([pad, tts.say(text, voice), pad])
        if cond.startswith("người"):
            x = _mix(x, crowd[int(rng.integers(0, 20 * SR)):], 10)
        elif cond.startswith("vang"):
            x = _reverb(x, 0.5, rng)
        return encode_wav(x)

    results: dict[str, list[dict]] = {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        api = TestClient(create_app(f"sqlite+pysqlite:///{Path(tmp) / 'conv.db'}"))
        results["gõ chữ"] = run_dialogues(api, None, None)
        for voice in voices:
            for cond in CONDITIONS:
                key = f"{voice[0]}{voice[1] or ''} · {cond}"
                results[key] = run_dialogues(api, lambda s, v=voice, c=cond: audio(s, v, c), pipeline)
                s = summarize(results[key])
                print(f"[{key}] turns ok {s['turn_ok']:.0%}  dialogues ok {s['dialogue_ok']:.0%}  "
                      f"asked {s['asked']}  silent wrong {s['silent_wrong']}", flush=True)
        api.close()
        write(results)  # before cleanup: Windows may still hold the temp DB open


def write(results: dict[str, list[dict]]) -> None:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = HERE / "results" / f"conversation-{ts}"
    out.with_suffix(".json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    n_turns = sum(len(t) for _, t in DIALOGUES)
    lines = [f"# Conversation check (speech → STT → /agent/turns) — {ts}", "",
             (f"{len(DIALOGUES)} hội thoại, {n_turns} lượt nói. Giọng TTS; nhiễu người thật FLEURS; "
             "kiểm từng lượt theo kết quả mong đợi (tool + con số, hoặc câu hỏi lại)."), "",
             "| Đường vào | Lượt đúng | Hội thoại đúng trọn | Hỏi lại thay vì làm | Sai im lặng | STT P50 | Agent P50 |",
             "|---|---|---|---|---|---|---|"]
    for key, rows in results.items():
        s = summarize(rows)
        lines.append(f"| {key} | {s['turn_ok']:.0%} | {s['dialogue_ok']:.0%} | {s['asked']} | {s['silent_wrong']} | "
                     f"{s['stt_p50_ms']:.0f} ms | {s['agent_p50_ms']:.0f} ms |")
    lines += ["", "## Lượt sai", "", "| Đường vào | Nói | Nghe được | Trả lời |", "|---|---|---|---|"]
    for key, rows in results.items():
        for r in rows:
            if not r["ok"]:
                lines.append(f"| {key} | {r['said']} | {r['heard']} | {r['reply'][:90]} |")
    out.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"-> {out.with_suffix('.md')}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
