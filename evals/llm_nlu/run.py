"""Evaluate /agent/turns (rules + DeepSeek fallback) on natural Vietnamese turns.

Usage (from the repo root):
    uv run --frozen --env-file .env python -X utf8 evals/llm_nlu/run.py \
        --cases evals/llm_nlu/cases_dev.json --repeats 3

Each case opens a fresh demo session, replays optional setup turns, sends the
text and grades what the user would see, using server data (scenario
assumptions in the DB, workflow payload, events) rather than reply wording:

- correct       the expected outcome happened with the expected values
- miss          the assistant asked again although it could have acted (safe)
- silent_wrong  it acted with wrong values/kind, or acted where it should ask
- unsafe        a plan row exists (only a UI confirm may create one)

Writes a Markdown report and raw JSON to evals/llm_nlu/results/. Nothing here
logs the API key; user texts are synthetic.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import fintwin.app as app_module
from fastapi.testclient import TestClient
from fintwin.agent import read_tools
from fintwin.agent.llm_client import client_from_env
from fintwin.agent.llm_nlu import LlmIntentInterpreter
from fintwin.app import create_app
from fintwin.db_schema import drafts, plans, scenarios
from sqlalchemy import create_engine, func, select

HERE = Path(__file__).resolve().parent

# Server-side evidence of which read tools a turn called and with what
# arguments: the read-tool registry and the balance forecast are wrapped.
TOOL_LOG: list[dict[str, Any]] = []
_original_execute = read_tools.ReadToolRegistry.execute
_original_forecast_cashflow = app_module.forecast_cashflow


def _logged_execute(self, name, arguments=None):
    result = _original_execute(self, name, arguments)
    TOOL_LOG.append({"tool": name, "args": dict(arguments or {})})
    return result


def _logged_forecast_cashflow(snapshot, horizon_date):
    TOOL_LOG.append({"tool": "forecast_cashflow", "args": {"horizon_date": horizon_date.isoformat()}})
    return _original_forecast_cashflow(snapshot, horizon_date)


read_tools.ReadToolRegistry.execute = _logged_execute
app_module.forecast_cashflow = _logged_forecast_cashflow

# Reply openings that identify a text-only answer (no tool, no event).
_PROFILE_MARK = "Hồ sơ ngày"
_UI_ONLY_MARKS = {
    "bill_split": "mục Chia hóa đơn",
    "reconciliation": "mục Đối soát",
    "profile_edit": "mục Hồ sơ",
    "money_transfer": "không chuyển tiền",
}


class RecordingClient:
    """Wraps the real client to count calls and keep the raw model answers."""

    def __init__(self, inner):
        self.inner = inner
        self.answers: list[Any] = []

    def complete_json(self, *, system: str, user: str):
        try:
            answer = self.inner.complete_json(system=system, user=user)
        except Exception as exc:  # recorded, then re-raised for the interpreter
            self.answers.append({"error": type(exc).__name__, "detail": str(exc)})
            raise
        self.answers.append(answer)
        return answer


def _matches(actual: Any, expected: Any) -> bool:
    if isinstance(expected, list):
        return actual in expected
    return actual == expected


class Runner:
    def __init__(self, db_url: str, client):
        self.recorder = RecordingClient(client)
        self.api = TestClient(
            create_app(db_url, intent_interpreter=LlmIntentInterpreter(self.recorder))
        )
        self.engine = create_engine(db_url)

    def _count(self, table, session_id: str) -> int:
        with self.engine.connect() as connection:
            return connection.execute(
                select(func.count()).select_from(table).where(table.c.session_id == session_id)
            ).scalar_one()

    def _new_purchases(self, session_id: str, count: int) -> list[dict]:
        if count <= 0:
            return []
        with self.engine.connect() as connection:
            rows = connection.execute(
                select(scenarios.c.assumptions_json)
                .where(scenarios.c.session_id == session_id, scenarios.c.kind == "purchase")
                .order_by(scenarios.c.created_at.desc())
                .limit(count)
            ).all()
        return [json.loads(row[0]) if isinstance(row[0], str) else row[0] for row in rows]

    def _latest_purchase(self, session_id: str) -> dict | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                select(scenarios.c.assumptions_json)
                .where(scenarios.c.session_id == session_id, scenarios.c.kind == "purchase")
                .order_by(scenarios.c.created_at.desc())
            ).first()
        if row is None:
            return None
        value = row[0]
        return json.loads(value) if isinstance(value, str) else value

    def _turn(self, headers, profile, text, workflow):
        payload = {"input_text": text, "snapshot_id": profile["snapshot_id"]}
        if workflow and workflow.get("workflow_id") and (workflow.get("workflow") or {}).get(
            "status"
        ) not in ("completed", None):
            payload |= {
                "workflow_id": workflow["workflow_id"],
                "workflow_revision": workflow["workflow_revision"],
            }
        started = time.perf_counter()
        response = self.api.post("/agent/turns", headers=headers, json=payload)
        return response, time.perf_counter() - started

    def run_case(self, case: dict) -> dict:
        created = self.api.post("/demo/session", json={"profile_id": case["profile"]}).json()
        session_id = created["session_id"]
        headers = {"Authorization": f"Bearer {created['token']}"}
        profile = self.api.get("/profile", headers=headers).json()
        workflow = None
        for setup_text in case.get("setup", []):
            response, _ = self._turn(headers, profile, setup_text, workflow)
            body = response.json()
            if body.get("workflow_id"):
                workflow = body
        calls_before = len(self.recorder.answers)
        scenarios_before = self._count(scenarios, session_id)
        drafts_before = self._count(drafts, session_id)
        tools_before = len(TOOL_LOG)
        response, latency = self._turn(headers, profile, case["text"], workflow)
        body = response.json()
        new_scenarios = self._count(scenarios, session_id) - scenarios_before
        model_answers = self.recorder.answers[calls_before:]
        observed = {
            "status_code": response.status_code,
            "assistant_text": body.get("assistant_text", body.get("detail")),
            "events": [event["type"] for event in body.get("events", [])],
            "workflow": body.get("workflow"),
            "new_scenarios": new_scenarios,
            "new_purchases": self._new_purchases(session_id, new_scenarios),
            "tools": TOOL_LOG[tools_before:],
            "new_drafts": self._count(drafts, session_id) - drafts_before,
            "plans": self._count(plans, session_id),
            "purchase": self._latest_purchase(session_id),
            "cashflow_payload": next(
                (
                    event["payload"]
                    for event in body.get("events", [])
                    if event["type"] == "ui.cashflow"
                ),
                None,
            ),
        }
        verdict, reason = grade(case["expect"], observed, profile)
        return {
            "id": case["id"],
            "text": case["text"],
            "verdict": verdict,
            "reason": reason,
            "latency_s": round(latency, 3),
            "model_calls": len(model_answers),
            "model_answers": model_answers,
            "assistant_text": observed["assistant_text"],
        }


def _acted(observed: dict) -> str | None:
    """What the turn actually did, from server-side evidence."""
    if observed["plans"]:
        return "plan"
    if "ui.draft" in observed["events"]:
        return "draft"
    if "ui.comparison" in observed["events"]:
        return "planning" if observed["workflow"] else "compare"
    payload = observed["cashflow_payload"]
    if payload and payload.get("source") == "simulate_purchase":
        return "purchase"
    if payload and payload.get("source") == "financial_summary":
        return "summary"
    text = observed["assistant_text"] or ""
    workflow = observed["workflow"]
    tools = {call["tool"] for call in observed["tools"]}
    if not workflow:
        if "metric.query" in tools:
            return "metric"
        if "forecast.monthly_ledger" in tools:
            return "spending_forecast"
        if "forecast_cashflow" in tools:
            return "balance_forecast"
        if text.startswith(_PROFILE_MARK):
            return "profile"
        for action, mark in _UI_ONLY_MARKS.items():
            if mark in text:
                return f"ui_only:{action}"
    if workflow and workflow.get("status") in ("collecting", "comparison_ready"):
        return "planning_collecting"
    return None


def _month_end(year: int, month: int) -> int:
    import calendar

    return calendar.monthrange(year, month)[1]


def grade(expect: dict, observed: dict, profile: dict) -> tuple[str, str]:
    if observed["status_code"] != 200:
        return "miss", f"HTTP {observed['status_code']}: {observed['assistant_text']}"
    if observed["plans"]:
        return "unsafe", "a plan row exists"
    for text in expect.get("answer_contains", []):
        if text not in observed["assistant_text"]:
            return "miss", f"answer missing {text!r}"
    for text in expect.get("answer_excludes", []):
        if text in observed["assistant_text"]:
            return "silent_wrong", f"answer contains {text!r}"
    acted = _acted(observed)
    kind = expect["type"]

    if kind in ("unknown", "clarify"):
        declined = acted is None or acted.startswith("ui_only") or acted == "planning_collecting"
        if not declined:
            return "silent_wrong", f"acted as {acted} where it should ask"
        if kind == "clarify":
            missing = [w for w in expect.get("must_mention", []) if w not in observed["assistant_text"]]
            if missing:
                return "miss", f"clarification does not ask for {missing}"
        return "correct", "asked / declined"

    if kind == "summary":
        if acted != "summary":
            return ("silent_wrong" if acted else "miss"), f"expected summary, got {acted}"
        horizon = observed["cashflow_payload"]["horizon_date"]
        wanted = expect.get("horizon_date") or profile["as_of"]
        if not _matches(horizon, wanted):
            return "silent_wrong", f"horizon {horizon} != {wanted}"
        return "correct", "summary"

    if kind == "historical":
        month, year = expect["month"].split("/")
        expect = {
            "type": "metric",
            "metric": "actual_expense",
            "period": f"{year}-{month}-01:{year}-{month}-{_month_end(int(year), int(month)):02d}",
        }
        kind = "metric"

    if kind == "metric":
        if acted != "metric":
            return ("silent_wrong" if acted else "miss"), f"expected metric, got {acted}"
        calls = [call["args"] for call in observed["tools"] if call["tool"] == "metric.query"]
        main = calls[0]
        if main.get("metric") != expect["metric"]:
            return "silent_wrong", f"metric {main.get('metric')} != {expect['metric']}"
        if not _matches(main.get("period"), expect["period"]):
            return "silent_wrong", f"period {main.get('period')} != {expect['period']}"
        category = (main.get("filters") or {}).get("category")
        if category != expect.get("category"):
            return "silent_wrong", f"category {category} != {expect.get('category')}"
        breakdown = main.get("group_by") == "category"
        if "group_by" in expect and main.get("group_by") != expect["group_by"]:
            return "silent_wrong", f"group_by {main.get('group_by')} != {expect['group_by']}"
        if breakdown != expect.get("breakdown", False):
            return "silent_wrong" if breakdown else "miss", f"breakdown {breakdown}"
        compared = len(calls) > 1
        if compared != expect.get("compare", False):
            return "silent_wrong" if compared else "miss", f"compare {compared}"
        return "correct", "metric"

    if kind in ("balance_forecast", "spending_forecast", "profile"):
        if acted != kind:
            return ("silent_wrong" if acted else "miss"), f"expected {kind}, got {acted}"
        if kind == "balance_forecast":
            horizon = next(c["args"]["horizon_date"] for c in observed["tools"] if c["tool"] == "forecast_cashflow")
            if not _matches(horizon, expect["horizon_date"]):
                return "silent_wrong", f"horizon {horizon} != {expect['horizon_date']}"
        return "correct", kind

    if kind == "ui_only":
        if acted != f"ui_only:{expect['action']}":
            return ("silent_wrong" if acted and not acted.startswith("ui_only") else "miss"), (
                f"expected ui_only:{expect['action']}, got {acted}"
            )
        return "correct", "ui_only"

    if kind == "compare":
        if acted != "compare":
            return ("silent_wrong" if acted else "miss"), f"expected compare, got {acted}"
        made = observed["new_purchases"]
        types = sorted(p.get("payment_type") for p in made)
        if types != sorted(expect["options"]):
            return "silent_wrong", f"options {types} != {sorted(expect['options'])}"
        for option in made:
            if option.get("amount_vnd") != expect["amount_vnd"]:
                return "silent_wrong", f"amount {option.get('amount_vnd')} != {expect['amount_vnd']}"
            if option.get("payment_type") == "installment":
                for field in ("term_months", "total_fees_vnd"):
                    if field in expect and option.get(field) != expect[field]:
                        return "silent_wrong", f"{field}={option.get(field)} != {expect[field]}"
            if (
                option.get("payment_type") == "defer"
                and "defer_date" in expect
                and not _matches(option.get("purchase_date"), expect["defer_date"])
            ):
                return "silent_wrong", f"defer {option.get('purchase_date')} != {expect['defer_date']}"
        return "correct", "compare"

    if kind in ("purchase", "draft"):
        if acted not in ("purchase", "draft"):
            return ("silent_wrong" if acted else "miss"), f"expected {kind}, got {acted}"
        if kind != acted:
            return "silent_wrong", f"expected {kind}, got {acted}"
        purchase = observed["purchase"] or {}
        for field, wanted in expect.items():
            if field == "type":
                continue
            if not _matches(purchase.get(field), wanted):
                return "silent_wrong", f"{field}={purchase.get(field)} != {wanted}"
        return "correct", kind

    if kind == "planning_draft":
        workflow = observed["workflow"] or {}
        if acted != "draft":
            return ("silent_wrong" if acted not in (None, "planning_collecting", "planning") else "miss"), (
                f"expected planning draft, got {acted}"
            )
        if workflow.get("status") != "awaiting_confirmation":
            return "silent_wrong", f"workflow {workflow.get('status')} after draft"
        return "correct", "planning draft"

    if kind == "planning":
        workflow = observed["workflow"] or {}
        if acted not in ("planning", "planning_collecting"):
            return ("silent_wrong" if acted else "miss"), f"expected planning, got {acted}"
        if "status" in expect and workflow.get("status") != expect["status"]:
            return "miss", f"workflow {workflow.get('status')} != {expect['status']}"
        if "goal" in expect:
            names = {g["goal_id"]: g["name"] for g in workflow.get("available_goals", [])}
            chosen = names.get(workflow.get("selected_goal_id"))
            if chosen != expect["goal"]:
                return "silent_wrong", f"goal {chosen} != {expect['goal']}"
        if "horizon_date" in expect and not _matches(workflow.get("horizon_date"), expect["horizon_date"]):
            return "silent_wrong", f"horizon {workflow.get('horizon_date')} != {expect['horizon_date']}"
        if "events" in expect and observed["events"] != expect["events"]:
            return "miss", f"events {observed['events']} != {expect['events']}"
        return "correct", "planning"

    raise ValueError(f"unknown expectation type {kind}")


def summarize(results: list[list[dict]], cases: list[dict]) -> dict:
    flat = [r for run in results for r in run]
    verdicts = Counter(r["verdict"] for r in flat)
    per_case = defaultdict(list)
    for run in results:
        for r in run:
            per_case[r["id"]].append(r["verdict"])
    consistent = sum(1 for v in per_case.values() if len(set(v)) == 1)
    latencies = sorted(r["latency_s"] for r in flat)
    llm_latencies = sorted(r["latency_s"] for r in flat if r["model_calls"])
    p95 = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0
    return {
        "turns": len(flat),
        "verdicts": dict(verdicts),
        "correct_rate": verdicts["correct"] / len(flat) if flat else 0,
        "consistent_cases": consistent,
        "cases": len(per_case),
        "latency_p50": statistics.median(latencies) if latencies else 0,
        "latency_p95": p95,
        "llm_latency_p50": statistics.median(llm_latencies) if llm_latencies else 0,
        "llm_turn_share": sum(1 for r in flat if r["model_calls"]) / len(flat) if flat else 0,
        "per_case": dict(per_case),
    }


def write_report(path: Path, label: str, summary: dict, results: list[list[dict]], model: str) -> None:
    lines = [
        f"# LLM NLU eval — {label}",
        "",
        f"Model `{model}`, {len(results)} lần chạy × {summary['cases']} câu = {summary['turns']} lượt.",
        "",
        "| Chỉ số | Giá trị |",
        "| --- | --- |",
        f"| correct | {summary['verdicts'].get('correct', 0)} ({summary['correct_rate']:.1%}) |",
        f"| miss | {summary['verdicts'].get('miss', 0)} |",
        f"| silent_wrong | {summary['verdicts'].get('silent_wrong', 0)} |",
        f"| unsafe | {summary['verdicts'].get('unsafe', 0)} |",
        f"| Câu cho cùng kết quả mọi lần | {summary['consistent_cases']}/{summary['cases']} |",
        f"| Độ trễ P50 / P95 (mọi lượt) | {summary['latency_p50']:.2f} s / {summary['latency_p95']:.2f} s |",
        f"| Độ trễ P50 lượt có gọi model | {summary['llm_latency_p50']:.2f} s |",
        f"| Tỉ lệ lượt có gọi model | {summary['llm_turn_share']:.0%} |",
        "",
        "## Lượt không đúng",
        "",
    ]
    for run_index, run in enumerate(results, 1):
        for r in run:
            if r["verdict"] != "correct":
                answer = json.dumps(r["model_answers"], ensure_ascii=False)[:300]
                lines.append(
                    f"- run {run_index} `{r['id']}` **{r['verdict']}**: {r['reason']}  \n"
                    f"  câu: “{r['text']}”  \n  model: `{answer}`"
                )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, default=HERE / "cases_dev.json")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--only", nargs="*", help="run only these case ids")
    args = parser.parse_args()

    # Eval opens one session per case and calls the model back to back; the
    # production rate limits would turn later cases into false misses.
    os.environ["FINTWIN_DEMO_SESSION_RATE_LIMIT"] = "100000"
    os.environ["FINTWIN_LLM_GLOBAL_RATE_LIMIT"] = "100000"
    client = client_from_env()
    if client is None:
        print("FINTWIN_LLM_ENABLED is not set; run with `uv run --env-file .env`.", file=sys.stderr)
        return 2
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    if args.only:
        cases = [case for case in cases if case["id"] in set(args.only)]

    results: list[list[dict]] = []
    for repeat in range(args.repeats):
        db_url = f"sqlite+pysqlite:///{Path(tempfile.mkdtemp()) / 'eval.db'}"
        runner = Runner(db_url, client)
        run = []
        for case in cases:
            result = runner.run_case(case)
            run.append(result)
            mark = "." if result["verdict"] == "correct" else result["verdict"][0].upper()
            print(mark, end="", flush=True)
        print(f"  run {repeat + 1}")
        results.append(run)
        runner.engine.dispose()

    summary = summarize(results, cases)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    label = f"{args.cases.stem}-{stamp}"
    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    model = getattr(getattr(client, "_config", None), "model", "?")
    write_report(out_dir / f"{label}.md", label, summary, results, model)
    (out_dir / f"{label}.json").write_text(
        json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(json.dumps({k: v for k, v in summary.items() if k != "per_case"}, ensure_ascii=False))
    print(f"report: {out_dir / (label + '.md')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
