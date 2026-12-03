"""Bounded adaptive read loop: the model chooses read-only tools, the server runs and phrases them.

Unit tests drive ``run_read_loop`` with a scripted model and fake tools; the API test drives a
question no typed route understands through ``/agent/turns``. The contract: only allowlisted tools
with strict arguments run, at most two rounds and four calls, the model never sees an amount, an
unsafe draft falls back to a plain listing, and nothing is ever written.
"""

from __future__ import annotations

import json
import re
from datetime import date

from fastapi.testclient import TestClient
from fintwin.agent.llm_nlu import LlmIntentInterpreter
from fintwin.agent.read_loop import (
    MAX_CALLS,
    MAX_ROUNDS,
    ToolFact,
    ToolNoData,
    run_read_loop,
)
from fintwin.app import create_app
from fintwin.db_schema import drafts, plans, profile_context_drafts, scenarios
from sqlalchemy import create_engine, func, select

AS_OF = date(2026, 12, 3)
MONTHS = ("2026-09", "2026-10")
QUESTION = "kể cho mình nghe tiền của mình đi đâu hết dạo này"


class Script:
    """Scripted model: planner answers in order, then one writer answer."""

    def __init__(self, plans, reply=None):
        self.plans = list(plans)
        self.reply = reply
        self.seen: list[dict] = []

    def __call__(self, system, user):
        payload = json.loads(user)
        self.seen.append(payload)
        if "round" in payload:
            return self.plans.pop(0) if self.plans else None
        return {"reply": self.reply} if self.reply is not None else None


def _call(tool, **args):
    return {"tool": tool, "args": args}


def _run(script, tools, months=MONTHS):
    return run_read_loop(
        QUESTION,
        ask=script,
        tools=tools,
        months=months,
        snapshot_id="snap_1",
        turn_id=1,
        as_of=AS_OF,
    )


def _cashflow(_args):
    return [ToolFact("tỷ lệ chi tiêu trên thu nhập", "ratio", 0.9), ToolFact("tổng dư nợ", "money_vnd", 0)]


def test_the_planned_tool_runs_and_the_draft_shows_server_figures():
    script = Script([{"calls": [_call("cashflow_stability")]}], "Bạn chi {{f1}} thu nhập, nợ {{f2}}.")

    outcome = _run(script, {"cashflow_stability": _cashflow})

    assert outcome.text.startswith("Bạn chi 90% thu nhập, nợ 0 đồng.")
    assert outcome.tools_used == ("cashflow_stability",)


def test_the_model_is_never_sent_an_amount_only_labels_months_and_statuses():
    script = Script([{"calls": [_call("cashflow_stability")]}], "Ổn {{f2}}.")

    _run(script, {"cashflow_stability": lambda _a: [ToolFact("tổng dư nợ", "money_vnd", 123_456_789)]})

    seen = " ".join(json.dumps(item, ensure_ascii=False) for item in script.seen).replace(QUESTION, "")
    assert not re.search(r"\d{5,}", seen)
    assert script.seen[0]["months"] == list(MONTHS)


def test_a_tool_outside_the_allowlist_or_with_unexpected_arguments_is_never_run():
    ran = []

    def spy(_args):
        ran.append(_args)
        return [ToolFact("tổng dư nợ", "money_vnd", 1)]

    for bad in (
        {"calls": [_call("delete_everything")]},
        {"calls": [_call("profile_summary", user_id="someone-else")]},
        {"calls": [_call("monthly_metric", metric="actual_expense", month="2026-13")]},
        {"calls": [_call("monthly_metric", metric="made_up")]},
        {"calls": [], "ask": None, "extra": 1},
    ):
        outcome = _run(Script([bad]), {"profile_summary": spy, "monthly_metric": spy})
        assert outcome.text is None and outcome.question is None

    assert ran == []


def test_a_plan_with_more_calls_than_a_round_allows_is_rejected_whole():
    ran = []
    four = {"calls": [_call("profile_summary")] * 4}

    outcome = _run(Script([four]), {"profile_summary": lambda _a: ran.append(1) or []})

    assert outcome.text is None and ran == []


def test_the_same_call_is_run_once():
    runs = []

    def tool(_args):
        runs.append(1)
        return [ToolFact("tổng dư nợ", "money_vnd", 5)]

    outcome = _run(Script([{"calls": [_call("profile_summary")] * 3}], "Nợ {{f1}}."), {"profile_summary": tool})

    assert runs == [1] and outcome.text.startswith("Nợ 5 đồng.")


def test_no_data_in_round_one_lets_the_model_try_again_with_only_the_status():
    def metric(args):
        if args["month"] == "2026-10":
            return [ToolFact("chi tiêu thực tế tháng 10/2026", "money_vnd", 18_000_000)]
        raise ToolNoData

    script = Script(
        [
            {"calls": [_call("monthly_metric", metric="actual_expense", month="2026-11")]},
            {"calls": [_call("monthly_metric", metric="actual_expense", month="2026-10")]},
        ],
        "Tháng gần nhất bạn chi {{f1}}.",
    )

    outcome = _run(script, {"monthly_metric": metric})

    assert outcome.text.startswith("Tháng gần nhất bạn chi 18.000.000 đồng.")
    second_plan = next(item for item in script.seen if item.get("round") == 2)
    assert second_plan["done"] == [{"tool": "monthly_metric", "status": "no_data"}]


def test_the_loop_is_bounded_in_rounds_and_in_model_calls():
    def never(_args):
        raise ToolNoData

    script = Script([{"calls": [_call("profile_summary")]}, {"calls": [_call("cashflow_stability")]}] * 5)

    outcome = _run(script, {"profile_summary": never, "cashflow_stability": never})

    planner_calls = [item for item in script.seen if "round" in item]
    assert outcome.text is None and len(planner_calls) == MAX_ROUNDS and len(script.seen) <= MAX_ROUNDS + 1
    assert MAX_CALLS == 4


def test_a_clarifying_question_is_passed_on_only_when_it_is_safe():
    ok = _run(Script([{"calls": [], "ask": "Bạn muốn xem phần chi tiêu hay thu nhập?"}]), {})
    with_number = _run(Script([{"calls": [], "ask": "Bạn muốn xem 3 tháng hay 6 tháng?"}]), {})
    two_questions = _run(Script([{"calls": [], "ask": "Chi tiêu? Hay thu nhập?"}]), {})
    claims_a_write = _run(Script([{"calls": [], "ask": "Mình đã lưu mục tiêu, bạn muốn xem tiếp không?"}]), {})

    assert ok.question == "Bạn muốn xem phần chi tiêu hay thu nhập?"
    assert with_number.question is None and two_questions.question is None and claims_a_write.question is None


def test_an_unsafe_draft_falls_back_to_a_plain_listing_of_the_facts():
    script = Script([{"calls": [_call("cashflow_stability")]}], "Bạn nên dành thêm 5.000.000 đồng mỗi tháng.")

    outcome = _run(script, {"cashflow_stability": _cashflow})

    assert outcome.text.startswith("Mình tra được từ dữ liệu của bạn: tỷ lệ chi tiêu trên thu nhập 90%")
    assert "5.000.000" not in outcome.text


def test_the_same_label_from_two_tools_is_listed_once():
    both = {"calls": [_call("profile_summary"), _call("cashflow_stability")]}
    tools = {
        "profile_summary": lambda _a: [ToolFact("tổng dư nợ", "money_vnd", 0)],
        "cashflow_stability": lambda _a: [ToolFact("tổng dư nợ", "money_vnd", 0), ToolFact("x", "text", "y")],
    }

    outcome = _run(Script([both], None), tools)

    assert outcome.text.count("tổng dư nợ") == 1


# ---- through the API -------------------------------------------------------------------------


class ApiModel:
    """Understanding says unknown; the small-talk call flags a data question; then plan and write."""

    def __init__(self, plan, reply):
        self.plan = plan
        self.reply = reply
        self.planner_payloads: list[dict] = []

    def complete_json(self, *, system, user):
        payload = json.loads(user)
        if "round" in payload:
            self.planner_payloads.append(payload)
            return self.plan if payload["round"] == 1 else {"calls": []}
        if "tools_used" in payload:
            return {"reply": self.reply}
        if "today" in payload:
            return {"intent": "unknown"}
        return {"reply": "Mình chưa tra được.", "data_question": True}


def _api(tmp_path, plan, reply):
    model = ApiModel(plan, reply)
    url = f"sqlite+pysqlite:///{tmp_path / 'loop.db'}"
    api = TestClient(create_app(url, intent_interpreter=LlmIntentInterpreter(model)))
    created = api.post("/demo/session", json={"profile_id": "standard"}).json()
    headers = {"Authorization": f"Bearer {created['token']}"}
    profile = api.get("/profile", headers=headers).json()
    return api, model, url, created["session_id"], headers, profile


def _say(api, headers, profile, text):
    response = api.post(
        "/agent/turns", headers=headers, json={"input_text": text, "snapshot_id": profile["snapshot_id"]}
    )
    assert response.status_code == 200, response.text
    return response.json()["assistant_text"]


def _writes(url, session_id):
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return sum(
                connection.execute(select(func.count()).select_from(table).where(table.c.session_id == session_id)).scalar_one()
                for table in (drafts, plans, scenarios, profile_context_drafts)
            )
    finally:
        engine.dispose()


def test_an_unrouted_data_question_is_answered_from_a_tool_the_model_chose(tmp_path):
    plan = {"calls": [_call("monthly_metric", metric="actual_expense", month=None, category=None, breakdown=True)]}
    api, model, url, session_id, headers, profile = _api(
        tmp_path, plan, "Tháng gần nhất bạn chi {{f1}}, nhiều nhất là {{f2}}."
    )

    text = _say(api, headers, profile, QUESTION)

    assert len(model.planner_payloads) == 1
    assert text.startswith("Tháng gần nhất bạn chi 18.000.000 đồng, nhiều nhất là ")
    assert "dữ liệu hồ sơ khai báo mô phỏng" in text
    assert _writes(url, session_id) == 0


def test_a_tool_that_finds_nothing_leaves_the_honest_reply_in_place(tmp_path):
    plan = {"calls": [_call("monthly_metric", metric="actual_expense", month="2025-01")]}
    api, _, _, _, headers, profile = _api(tmp_path, plan, "Không dùng được {{f1}}.")

    assert _say(api, headers, profile, QUESTION) == "Mình chưa tra được."


def test_the_loop_never_runs_for_a_question_the_model_does_not_flag_as_about_data(tmp_path):
    api, model, _, _, headers, profile = _api(tmp_path, {"calls": [_call("profile_summary")]}, "x")
    original = model.complete_json

    def small_talk_only(*, system, user):
        payload = json.loads(user)
        if "round" in payload or "tools_used" in payload:
            return original(system=system, user=user)
        return {"intent": "unknown"} if "today" in payload else {"reply": "Trời đẹp thật.", "data_question": False}

    model.complete_json = small_talk_only

    assert _say(api, headers, profile, "bạn thấy trời hôm nay có đẹp không") == "Trời đẹp thật."
    assert model.planner_payloads == []
