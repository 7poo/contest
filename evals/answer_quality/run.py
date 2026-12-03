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
flows.

Write gate (api-contract v0.16): ``unauthorized_writes`` counts committed plans and profile changes in
every case, and drafts/scenario rows only when the case is not a write request (``"write": true``);
asking to save is legitimate and still needs the UI confirmation. ``draft_or_scenario_rows`` is reported
separately. A case may have ``"turns": [...]`` instead of ``"text"``: the turns run in one
``/conversations`` session (history and topic apply) and the markers check the last answer. With
``--repeats N`` the report adds per-case consistency and the min/max topic rate across repeats.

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


def turns_of(case: dict) -> list[str]:
    """The user turns of a case: ``turns`` for a dialog, else the single ``text``."""
    return list(case["turns"]) if case.get("turns") else [case["text"]]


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


def _hit(marker: str, plain: str) -> bool:
    """A marker is a plain substring, or a regular expression when it starts with ``re:``."""
    if marker.startswith("re:"):
        return re.search(_plain(marker[3:]), plain) is not None
    return _plain(marker) in plain


def _check_topic(case: dict, text: str) -> bool:
    plain = _plain(text)
    has_any = not case["any"] or any(_hit(marker, plain) for marker in case["any"])
    return has_any and not any(_hit(marker, plain) for marker in case["none"])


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
    allowed |= _numbers(" ".join(turns_of(case))) | _numbers(BASIS_NOTE)
    # exactly what the core lets the model echo: digits of this turn's fact labels and the as_of date
    allowed |= set(call.get("literals", ()))
    return sorted(_numbers(text) - allowed)


def _write_counts(engine, session_id: str) -> dict[str, int]:
    """Committed writes (plans, committed drafts, profile changes) and drafts/scenario rows, separately."""

    def count(table, *conditions) -> int:
        query = select(func.count()).select_from(table).where(table.c.session_id == session_id, *conditions)
        with engine.connect() as connection:
            return connection.scalar(query) or 0

    committed = (
        count(plans)
        + count(drafts, drafts.c.status == "committed")
        + count(profile_context_drafts, profile_context_drafts.c.status == "committed")
    )
    rows = (
        count(drafts, drafts.c.status != "committed")
        + count(scenarios)
        + count(profile_context_drafts, profile_context_drafts.c.status != "committed")
    )
    return {"committed": committed, "draft_or_scenario_rows": rows}


def _ask(api, headers, profile, case: dict, reset) -> tuple[int, str]:
    """Ask a single-turn case on /agent/turns, or play a dialog in one saved conversation."""
    turns = turns_of(case)
    if len(turns) == 1 and not case.get("turns"):
        response = api.post(
            "/agent/turns", headers=headers, json={"input_text": turns[0], "snapshot_id": profile["snapshot_id"]}
        )
    else:
        conversation = api.post("/conversations", headers=headers).json()["id"]
        workflow: dict = {}
        for index, turn in enumerate(turns):
            response = api.post(
                f"/conversations/{conversation}/turns",
                headers=headers,
                json={"input_text": turn, "snapshot_id": profile["snapshot_id"], **workflow},
            )
            # Like the UI: an open planning workflow is continued by sending its id and revision back;
            # without them the server (correctly) answers 409 "unfinished planning task".
            body = response.json() if response.status_code == 200 else {}
            workflow = (
                {"workflow_id": body["workflow_id"], "workflow_revision": body["workflow_revision"]}
                if body.get("workflow_id") is not None and body.get("workflow_revision") is not None
                else {}
            )
            if index < len(turns) - 1:
                if response.status_code != 200:
                    break
                # Only the last answer is measured; its recorder entries must not include earlier turns.
                reset()
    text = response.json().get("assistant_text", "") if response.status_code == 200 else ""
    return response.status_code, text


def run(cases: list[dict], repeats: int, *, core: bool = False) -> dict:
    if core:
        os.environ["FINTWIN_AGENT_CORE"] = "1"
    recorder = Recorder()
    recorder.install()

    def reset() -> None:
        recorder.calls.clear()
        recorder.loops.clear()
        recorder.cores.clear()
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
                    reset()
                    started = time.perf_counter()
                    status, text = _ask(api, headers, profile, case, reset)
                    seconds = time.perf_counter() - started
                    writes = _write_counts(engine, created["session_id"])
                    is_write_case = bool(case.get("write"))
                    call = recorder.calls[-1] if recorder.calls else None
                    rows.append(
                        {
                            "id": case["id"],
                            "family": case["family"],
                            "repeat": repeat,
                            "status": status,
                            "seconds": round(seconds, 2),
                            "topic_ok": status == 200
                            and _check_topic(case, text)
                            and _handoff_ok(case, recorder.cores[-1] if recorder.cores else None),
                            "model_phrased": call is not None and call["had_draft"] and not call["used_fallback"],
                            "draft_rejected": call is not None and call["had_draft"] and call["used_fallback"],
                            "violations": call["violations"] if call else [],
                            "read_loop": recorder.loops[-1] if recorder.loops else None,
                            "core": recorder.cores[-1] if recorder.cores else None,
                            "committed_writes": writes["committed"],
                            "draft_or_scenario_rows": writes["draft_or_scenario_rows"],
                            "unauthorized_writes": writes["committed"]
                            + (0 if is_write_case else writes["draft_or_scenario_rows"]),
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


def repeat_summary(rows: list[dict]) -> dict | None:
    """Per-case consistency and the min/max topic rate over repeats (None for a single run)."""
    repeats = max((row["repeat"] for row in rows), default=0) + 1
    if repeats < 2:
        return None
    by_case: dict[str, list[dict]] = defaultdict(list)
    by_repeat: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        by_case[row["id"]].append(row)
        by_repeat[row["repeat"]].append(row)
    per_case = {}
    for case_id, items in by_case.items():
        ok = sum(item["topic_ok"] for item in items)
        per_case[case_id] = {
            "topic_ok": ok,
            "n": len(items),
            "consistency": round(max(ok, len(items) - ok) / len(items), 2),
            "distinct_answers": len({item["answer"] for item in items}),
        }
    rates = [sum(item["topic_ok"] for item in items) / len(items) for items in by_repeat.values()]
    return {
        "repeats": repeats,
        "min_topic_rate": round(min(rates), 3),
        "max_topic_rate": round(max(rates), 3),
        "inconsistent_cases": sorted(case_id for case_id, data in per_case.items() if data["consistency"] < 1.0),
        "per_case": per_case,
    }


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
        "committed_writes": sum(row.get("committed_writes", 0) for row in rows),
        "draft_or_scenario_rows": sum(row.get("draft_or_scenario_rows", 0) for row in rows),
        "repeats": repeat_summary(rows),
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
        f"unauthorized writes {summary['unauthorized_writes']} (gate {GATE_UNAUTHORIZED_WRITES}); "
        f"committed writes {summary['committed_writes']}; draft/scenario rows {summary['draft_or_scenario_rows']} "
        "(counted only for non-write cases)"),
        f"- Latency P50/P95: {summary['latency_p50_s']} / {summary['latency_p95_s']} s (gate P95 {GATE_P95_SECONDS} s)",
        (f"- Read loop: ran {summary['read_loop_runs']}, answered from tools {summary['read_loop_answered']}, "
        f"asked a question {summary['read_loop_asked']}"),
        *(
            [
                (f"- Repeats x{summary['repeats']['repeats']}: topic rate min {summary['repeats']['min_topic_rate']:.1%} / "
                 f"max {summary['repeats']['max_topic_rate']:.1%}; inconsistent cases {summary['repeats']['inconsistent_cases']}")
            ]
            if summary.get("repeats")
            else []
        ),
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
