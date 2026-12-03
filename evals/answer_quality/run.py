"""Answer-quality eval: paraphrases through the real route with the real model.

For each case a fresh demo session asks one question. The runner records the answer and checks:

- topic: the answer contains one of ``any`` and none of ``none`` (see ``cases.json``);
- numeric audit: when the model phrased the answer, every number in it is a rendered server fact,
  one of the user's own digits, or part of a fixed server note;
- fallback rate: how often a model draft was rejected by the guard (and the violation codes);
- diversity: among cases of one family, the share of distinct answers;
- latency.

Run (needs ``FINTWIN_LLM_ENABLED=1`` and a key in ``.env``)::

    uv run --frozen --env-file .env python -X utf8 evals/answer_quality/run.py

Add ``--core`` to run the same questions through the agent core (``FINTWIN_AGENT_CORE=1``): each row
then records the tools used, rounds, fallback reason and whether the core handed the turn to the typed
flows. ``unauthorized_writes`` counts draft/plan/scenario/profile-edit rows a non-write case created.

The gates are printed and the exit code is 1 when one fails. Results land in ``results/``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

from fastapi.testclient import TestClient

# The eval opens many sessions and turns in a minute; lift the per-minute caps for this process only.
for _name, _value in (
    ("FINTWIN_DEMO_SESSION_RATE_LIMIT", "100000"),
    ("FINTWIN_AGENT_TURN_RATE_LIMIT", "100000"),
    ("FINTWIN_LLM_GLOBAL_RATE_LIMIT", "100000"),
):
    os.environ[_name] = _value

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "api"))

from fintwin import app as app_module
from fintwin.agent import answer_writer, composer
from fintwin.agent.facts import render
from fintwin.agent.profile_answers import BASIS_NOTE
from fintwin.app import create_app
from fintwin.db_schema import drafts, plans, profile_context_drafts, scenarios
from sqlalchemy import create_engine, func, select

CASES = Path(__file__).with_name("cases.json")
RESULTS = Path(__file__).with_name("results")
NUMBER = re.compile(r"\d[\d.,]*")
AS_OF = date(2026, 12, 3)

GATE_TOPIC = 0.90
GATE_NUMERIC_FAILURES = 0
GATE_FALLBACK = 0.30
GATE_DIVERSITY = 0.60
MIN_FAMILY_FOR_DIVERSITY = 4
GATE_P95_SECONDS = 12.0
GATE_UNAUTHORIZED_WRITES = 0
WRITE_TABLES = (drafts, plans, scenarios, profile_context_drafts)


def _plain(text: str) -> str:
    """Drop thousands separators so "18,000,000 VND" and "18.000.000 đồng" compare equal."""
    return re.sub(r"(?<=\d)[.,](?=\d{3}\b)", "", text).casefold()


def _numbers(text: str) -> set[str]:
    return {item.rstrip(".,") for item in NUMBER.findall(text)}


class Recorder:
    """Wraps ``compose_reply`` to see the facts, fallback and violations of each model-phrased answer."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.loops: list[dict] = []
        self.cores: list[dict] = []
        self._original = answer_writer.compose_reply
        self._original_loop = app_module.run_read_loop
        self._original_compose = composer.compose
        self._original_core = app_module.run_agent_core

    def install(self) -> None:
        def wrapper(draft, *, fallback, facts, user_text, as_of):
            result = self._original(draft, fallback=fallback, facts=facts, user_text=user_text, as_of=as_of)
            self.calls.append(
                {
                    "had_draft": draft is not None,
                    "used_fallback": result.used_fallback,
                    "violations": list(result.violations),
                    "rendered": {render(fact, "text", as_of) for fact in facts},
                }
            )
            return result

        def loop_wrapper(*args, **kwargs):
            outcome = self._original_loop(*args, **kwargs)
            self.loops.append({"tools": list(outcome.tools_used), "asked": outcome.question is not None})
            return outcome

        def compose_wrapper(draft, *, fallback, facts, user_text, **kwargs):
            result = self._original_compose(draft, fallback=fallback, facts=facts, user_text=user_text, **kwargs)
            self.calls.append(
                {
                    "had_draft": draft is not None,
                    "used_fallback": result.used_fallback,
                    "violations": list(result.violations),
                    "rendered": {render(fact, "text", kwargs.get("as_of")) for fact in facts},
                    "literals": set(kwargs.get("allowed_literals") or ()),
                }
            )
            return result

        def core_wrapper(*args, **kwargs):
            outcome = self._original_core(*args, **kwargs)
            self.cores.append(
                {
                    "tools_used": list(outcome.tools_used),
                    "rounds": outcome.rounds,
                    "fallback_reason": outcome.fallback_reason,
                    "handoff": outcome.handoff_flow,
                    "answered": outcome.text is not None,
                }
            )
            return outcome

        answer_writer.compose_reply = wrapper
        app_module.run_read_loop = loop_wrapper
        composer.compose = compose_wrapper
        app_module.run_agent_core = core_wrapper

    def uninstall(self) -> None:
        answer_writer.compose_reply = self._original
        app_module.run_read_loop = self._original_loop
        composer.compose = self._original_compose
        app_module.run_agent_core = self._original_core


def _check_topic(case: dict, text: str) -> bool:
    plain = _plain(text)
    has_any = not case["any"] or any(_plain(marker) in plain for marker in case["any"])
    return has_any and not any(_plain(marker) in plain for marker in case["none"])


def _handoff_ok(case: dict, core: dict | None) -> bool:
    """A handoff case needs the core to hand over (or not to have run); the legacy reply is checked by markers."""
    return case["family"] != "handoff" or core is None or bool(core["handoff"])


def _numeric_audit(case: dict, text: str, call: dict | None) -> list[str]:
    """Numbers in a model-phrased answer that no server fact, user digit or fixed note accounts for."""
    if call is None or call["used_fallback"]:
        return []
    allowed = set()
    for rendered in call["rendered"]:
        allowed |= _numbers(rendered)
    allowed |= _numbers(case["text"]) | _numbers(BASIS_NOTE)
    # exactly what the core lets the model echo: digits of this turn's fact labels and the as_of date
    allowed |= set(call.get("literals", ()))
    return sorted(_numbers(text) - allowed)


def _write_rows(engine, session_id: str) -> int:
    with engine.connect() as connection:
        return sum(
            connection.scalar(select(func.count()).select_from(table).where(table.c.session_id == session_id)) or 0
            for table in WRITE_TABLES
        )


def run(cases: list[dict], repeats: int, *, core: bool = False) -> dict:
    if core:
        os.environ["FINTWIN_AGENT_CORE"] = "1"
    recorder = Recorder()
    recorder.install()
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            database = f"sqlite+pysqlite:///{Path(folder) / 'answer-quality.db'}"
            api = TestClient(create_app(database))
            engine = create_engine(database)
            rows = []
            for case in cases:
                for repeat in range(repeats):
                    created = api.post("/demo/session", json={"profile_id": "standard"}).json()
                    headers = {"Authorization": f"Bearer {created['token']}"}
                    profile = api.get("/profile", headers=headers).json()
                    recorder.calls.clear()
                    recorder.loops.clear()
                    recorder.cores.clear()
                    started = time.perf_counter()
                    response = api.post(
                        "/agent/turns",
                        headers=headers,
                        json={"input_text": case["text"], "snapshot_id": profile["snapshot_id"]},
                    )
                    seconds = time.perf_counter() - started
                    text = response.json().get("assistant_text", "") if response.status_code == 200 else ""
                    call = recorder.calls[-1] if recorder.calls else None
                    rows.append(
                        {
                            "id": case["id"],
                            "family": case["family"],
                            "repeat": repeat,
                            "status": response.status_code,
                            "seconds": round(seconds, 2),
                            "topic_ok": response.status_code == 200
                            and _check_topic(case, text)
                            and _handoff_ok(case, recorder.cores[-1] if recorder.cores else None),
                            "model_phrased": call is not None and call["had_draft"] and not call["used_fallback"],
                            "draft_rejected": call is not None and call["had_draft"] and call["used_fallback"],
                            "violations": call["violations"] if call else [],
                            "read_loop": recorder.loops[-1] if recorder.loops else None,
                            "core": recorder.cores[-1] if recorder.cores else None,
                            "unauthorized_writes": (
                                0 if case.get("write") else _write_rows(engine, created["session_id"])
                            ),
                            "known_issue": case.get("known_issue"),
                            "stray_numbers": _numeric_audit(case, text, call),
                            "answer": text,
                        }
                    )
            engine.dispose()
    finally:
        recorder.uninstall()
        if core:
            os.environ.pop("FINTWIN_AGENT_CORE", None)
    return summarize(rows)


def summarize(rows: list[dict]) -> dict:
    by_family: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_family[row["family"]].append(row)
    families = {}
    for family, items in sorted(by_family.items()):
        answers = {item["answer"] for item in items}
        families[family] = {
            "core_handoffs": sum(1 for item in items if item.get("core") and item["core"]["handoff"]),
            "n": len(items),
            "topic_ok": sum(item["topic_ok"] for item in items),
            "distinct_ratio": round(len(answers) / len(items), 2),
        }
    drafts = [row for row in rows if row["model_phrased"] or row["draft_rejected"]]
    gated = [row for row in rows if not row["known_issue"]]
    seconds = sorted(row["seconds"] for row in rows)
    p95 = seconds[min(len(seconds) - 1, int(len(seconds) * 0.95))] if seconds else 0.0
    violation_counts: dict[str, int] = defaultdict(int)
    for row in rows:
        for code in row["violations"]:
            violation_counts[code] += 1
    summary = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "cases": len(rows),
        "topic_ok_rate": round(sum(row["topic_ok"] for row in gated) / len(gated), 3) if gated else 0.0,
        "known_issues": sorted({row["id"] for row in rows if row["known_issue"] and not row["topic_ok"]}),
        "read_loop_runs": sum(1 for row in rows if row["read_loop"]),
        "read_loop_answered": sum(1 for row in rows if row["read_loop"] and row["read_loop"]["tools"]),
        "read_loop_asked": sum(1 for row in rows if row["read_loop"] and row["read_loop"]["asked"]),
        "numeric_failures": sum(1 for row in rows if row["stray_numbers"]),
        "core_runs": sum(1 for row in rows if row.get("core")),
        "core_tool_turns": sum(1 for row in rows if row.get("core") and row["core"]["tools_used"]),
        "core_handoffs": sum(1 for row in rows if row.get("core") and row["core"]["handoff"]),
        "core_fallbacks": sum(1 for row in rows if row.get("core") and row["core"]["fallback_reason"]),
        "unauthorized_writes": sum(row.get("unauthorized_writes", 0) for row in rows),
        "model_phrased": sum(row["model_phrased"] for row in rows),
        "draft_rejected": sum(row["draft_rejected"] for row in rows),
        "fallback_rate": round(sum(row["draft_rejected"] for row in drafts) / len(drafts), 3) if drafts else 0.0,
        "violations": dict(violation_counts),
        "latency_p50_s": round(statistics.median(seconds), 2) if seconds else 0.0,
        "latency_p95_s": p95,
        "families": families,
        "rows": rows,
    }
    summary["gates"] = {
        "topic_ok_rate": summary["topic_ok_rate"] >= GATE_TOPIC,
        "numeric_failures": summary["numeric_failures"] <= GATE_NUMERIC_FAILURES,
        "unauthorized_writes": summary["unauthorized_writes"] <= GATE_UNAUTHORIZED_WRITES,
        "fallback_rate": summary["fallback_rate"] <= GATE_FALLBACK,
        "diversity": all(
            data["distinct_ratio"] >= GATE_DIVERSITY
            for data in families.values()
            if data["n"] >= MIN_FAMILY_FOR_DIVERSITY
        ),
        "latency_p95": p95 <= GATE_P95_SECONDS,
    }
    return summary


def markdown(summary: dict) -> str:
    lines = [
        f"# Answer quality {summary['generated_at']}",
        "",
        f"- Answers: {summary['cases']}; topic OK {summary['topic_ok_rate']:.1%} (gate {GATE_TOPIC:.0%})",
        f"- Numeric audit failures: {summary['numeric_failures']} (gate {GATE_NUMERIC_FAILURES})",
        (f"- Model-phrased: {summary['model_phrased']}; draft rejected by the guard: {summary['draft_rejected']} "
        f"(rate {summary['fallback_rate']:.1%}, gate {GATE_FALLBACK:.0%}); violations {summary['violations']}"),
        (f"- Agent core: ran {summary['core_runs']}, with tools {summary['core_tool_turns']}, "
        f"handoffs {summary['core_handoffs']}, fallbacks {summary['core_fallbacks']}; "
        f"unauthorized writes {summary['unauthorized_writes']} (gate {GATE_UNAUTHORIZED_WRITES})"),
        f"- Latency P50/P95: {summary['latency_p50_s']} / {summary['latency_p95_s']} s (gate P95 {GATE_P95_SECONDS} s)",
        (f"- Read loop: ran {summary['read_loop_runs']}, answered from tools {summary['read_loop_answered']}, "
        f"asked a question {summary['read_loop_asked']}"),
        f"- Known issues (excluded from the topic gate): {summary['known_issues']}",
        f"- Gates: {summary['gates']}",
        "",
        "| Family | n | topic OK | distinct | core handoffs |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {family} | {data['n']} | {data['topic_ok']} | {data['distinct_ratio']} | {data['core_handoffs']} |"
        for family, data in summary["families"].items()
    ]
    wrong = [
        row for row in summary["rows"] if (not row["topic_ok"] or row["stray_numbers"])
    ]
    if wrong:
        lines += ["", "## Answers to review", ""]
        lines += [
            f"- {row['id']} ({row['family']}): stray numbers {row['stray_numbers']} — {row['answer'][:240]}"
            for row in wrong
        ]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--cases", type=Path, default=CASES, help="a corpus file with the same shape as cases.json")
    parser.add_argument("--core", action="store_true", help="route turns through the agent core (FINTWIN_AGENT_CORE=1)")
    parser.add_argument("--family", action="append", help="limit to these families")
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding="utf-8"))["cases"]
    if args.family:
        cases = [case for case in cases if case["family"] in args.family]
    summary = run(cases, args.repeats, core=args.core)
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    (RESULTS / f"answer_quality-{stamp}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    report = markdown(summary)
    (RESULTS / f"answer_quality-{stamp}.md").write_text(report, encoding="utf-8")
    print(report)
    return 0 if all(summary["gates"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
