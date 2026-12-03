"""The agent reads the profile context and the counterparty dimension through typed tools.

Every figure in a reply must be one the server computed (`/profile/context`,
`top_counterparties`), a read never writes, and a question that only sounds
similar (a planning goal, a purchase, an ordinary spending total) must not be
captured by the new intents.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from fintwin.agent.insights import parse_insight_intent
from fintwin.agent.llm_nlu import LlmIntentInterpreter
from fintwin.agent.vi_format import format_vnd
from fintwin.app import create_app
from fintwin.db_schema import drafts, plans, scenarios
from sqlalchemy import create_engine, func, select

AS_OF = date(2026, 11, 28)


class FakeModel:
    def __init__(self, answer):
        self.answer = answer

    def complete_json(self, *, system: str, user: str):
        return self.answer


def _answer(**fields):
    base = {"intent": "unknown", "horizon_date": None, "month": None, "purchase": None}
    base.update(fields)
    return base


def _setup(tmp_path, profile_id, answer=None):
    interpreter = LlmIntentInterpreter(FakeModel(answer)) if answer is not None else None
    url = f"sqlite+pysqlite:///{tmp_path / 'agent-context.db'}"
    api = TestClient(create_app(url, intent_interpreter=interpreter))
    created = api.post("/demo/session", json={"profile_id": profile_id}).json()
    headers = {"Authorization": f"Bearer {created['token']}"}
    profile = api.get("/profile", headers=headers).json()
    return api, url, created["session_id"], headers, profile


def _turn(api, headers, profile, text):
    response = api.post(
        "/agent/turns", headers=headers, json={"input_text": text, "snapshot_id": profile["snapshot_id"]}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _vnd(value):
    return format_vnd(value, channel="text")


def _writes(url, session_id):
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return sum(
                connection.execute(
                    select(func.count()).select_from(table).where(table.c.session_id == session_id)
                ).scalar_one()
                for table in (drafts, plans, scenarios)
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("text", "kind", "focus"),
    [
        ("Tôi còn nợ bao nhiêu?", "profile_overview", "debt"),
        ("Khoản vay của mình lãi suất bao nhiêu", "profile_overview", "debt"),
        ("Tôi có bảo hiểm nào chưa", "profile_overview", "insurance"),
        ("Tài sản ròng của tôi là bao nhiêu", "profile_overview", "assets"),
        ("Quỹ dự phòng của tôi đã đủ chưa", "profile_overview", "reserve"),
        ("Tài chính của tôi có rủi ro gì không", "profile_overview", "risk"),
        ("Người phụ thuộc của mình là mấy người", "profile_overview", "household"),
        ("Sắp tới tôi có khoản chi lớn nào không", "profile_overview", "upcoming"),
    ],
)
def test_profile_context_questions_are_read_by_rules(text, kind, focus):
    intent = parse_insight_intent(text, as_of=AS_OF)

    assert intent is not None
    assert (intent.kind, intent.focus) == (kind, focus)


@pytest.mark.parametrize(
    ("text", "direction"),
    [
        ("Tôi chuyển tiền nhiều nhất cho ai?", "expense"),
        ("Tôi trả nhiều nhất cho ai trong 3 tháng gần đây", "expense"),
        ("Tôi nhận tiền nhiều nhất từ ai?", "income"),
        ("Ai trả tôi nhiều nhất", "income"),
    ],
)
def test_counterparty_questions_are_read_by_rules(text, direction):
    intent = parse_insight_intent(text, as_of=AS_OF)

    assert intent is not None and intent.kind == "counterparty_rank"
    assert intent.counterparty.direction == direction


def test_counterparty_question_keeps_an_explicit_whole_month():
    intent = parse_insight_intent("Tháng 10/2026 tôi chi nhiều nhất cho ai?", as_of=AS_OF)

    assert intent.counterparty.period_start == date(2026, 10, 1)
    assert intent.counterparty.period_end == date(2026, 10, 31)


@pytest.mark.parametrize(
    "text",
    [
        "Lập kế hoạch cho quỹ khẩn cấp và chuyến du lịch của mình",
        "Ưu tiên quỹ khẩn cấp trước",
        "Tháng này tôi chi bao nhiêu?",
        "Tháng 10/2026 chi nhiều nhất vào đâu?",
        "Chia tiền ăn với bạn",
        "Mình muốn mua laptop 20 triệu trả góp",
        "Chuyển tiền cho mẹ 2 triệu",
        "Sửa lại quỹ dự phòng của tôi",
    ],
)
def test_similar_sounding_requests_are_not_captured_by_the_new_intents(text):
    intent = parse_insight_intent(text, as_of=AS_OF)

    assert intent is None or intent.kind not in {"profile_overview", "counterparty_rank"}


def test_debt_answer_repeats_the_context_figures_and_names_the_basis(tmp_path):
    api, url, session_id, headers, profile = _setup(tmp_path, "steady_salary")
    context = api.get("/profile/context", headers=headers).json()
    debt = context["debts"][0]

    turn = _turn(api, headers, profile, "Tôi còn nợ bao nhiêu?")

    text = turn["assistant_text"]
    assert _vnd(debt["balance_vnd"]) in text
    assert _vnd(debt["monthly_payment_vnd"]) in text
    assert _vnd(context["assessment"]["total_debt_vnd"]) in text
    assert "mô phỏng" in text
    assert turn["events"] == [] and turn["workflow_id"] is None
    assert _writes(url, session_id) == 0


def test_risk_answer_lists_exactly_the_server_ranked_risks(tmp_path):
    api, _, _, headers, profile = _setup(tmp_path, "tight_budget")
    risks = api.get("/profile/context", headers=headers).json()["assessment"]["risks"]
    assert any(item["code"] == "high_interest_debt" for item in risks)

    text = _turn(api, headers, profile, "Tài chính của tôi có rủi ro gì không")["assistant_text"]

    assert "lãi suất cao" in text
    assert text.count("mức cao") == sum(item["severity"] == "high" for item in risks)


def test_overview_without_a_ledger_gap_says_nothing_about_it_and_with_one_says_so(tmp_path):
    api, _, _, headers, profile = _setup(tmp_path, "standard")
    gaps = api.get("/profile/context", headers=headers).json()["assessment"]["data_gaps"]
    assert "declared_vs_actual_expense_differ" in gaps

    text = _turn(api, headers, profile, "Tài sản ròng của tôi là bao nhiêu")["assistant_text"]

    assert "lệch" in text


def test_counterparty_answer_matches_the_semantic_query_and_discloses_the_default_period(tmp_path):
    api, url, session_id, headers, profile = _setup(tmp_path, "steady_salary")
    query = {
        "operation": "top_counterparties",
        "start_date": "2026-08-01",
        "end_date": "2026-10-31",
        "direction": "expense",
        "limit": 5,
    }
    ranked = api.post(
        "/tools/semantic-query",
        headers=headers,
        json={"snapshot_id": profile["snapshot_id"], "query": query},
    ).json()

    turn = _turn(api, headers, profile, "Tôi chuyển tiền nhiều nhất cho ai?")

    text = turn["assistant_text"]
    assert "ba tháng gần nhất" in text
    for group in ranked["groups"]:
        assert group["alias"] in text
        assert _vnd(group["amount_vnd"]) in text
    assert text.index(ranked["groups"][0]["alias"]) < text.index(ranked["groups"][-1]["alias"])
    assert _vnd(ranked["total_vnd"]) in text
    assert _writes(url, session_id) == 0


def test_income_counterparty_answer_names_the_employer(tmp_path):
    api, _, _, headers, profile = _setup(tmp_path, "steady_salary")

    text = _turn(api, headers, profile, "Tháng 10/2026 tôi nhận tiền nhiều nhất từ ai?")["assistant_text"]

    assert "Công ty" in text and "nguồn thu nhiều nhất" in text


def test_counterparty_question_for_a_future_month_falls_back_and_says_so(tmp_path):
    api, _, _, headers, profile = _setup(tmp_path, "steady_salary")

    text = _turn(api, headers, profile, "Tháng 12/2026 tôi chi nhiều nhất cho ai?")["assistant_text"]

    assert "chỉ đến 31/10/2026" in text and "ba tháng gần nhất" in text


def test_semantic_query_route_ranks_counterparties_without_exposing_identifiers(tmp_path):
    api, _, session_id, headers, profile = _setup(tmp_path, "variable_income")
    query = {"operation": "top_counterparties", "start_date": "2026-10-01", "end_date": "2026-10-31"}
    body = {"snapshot_id": profile["snapshot_id"], "query": query}

    ok = api.post("/tools/semantic-query", headers=headers, json=body)
    stale = api.post(
        "/tools/semantic-query", headers=headers, json={**body, "snapshot_id": "not-the-snapshot"}
    )
    smuggled = api.post(
        "/tools/semantic-query",
        headers=headers,
        json={**body, "query": {**query, "session_id": "someone-else"}},
    )

    assert ok.status_code == 200
    assert session_id not in ok.text and "counterparty_id" not in ok.text
    assert stale.status_code == 409
    assert smuggled.status_code == 422


def test_model_reading_can_pick_profile_overview_and_counterparty_rank(tmp_path):
    api, _, _, headers, profile = _setup(
        tmp_path, "steady_salary", _answer(intent="profile_overview", focus="insurance")
    )

    text = _turn(api, headers, profile, "mình có đủ đồ phòng thân chưa nhỉ")["assistant_text"]

    assert "Bảo hiểm" in text

    api, _, _, headers, profile = _setup(
        tmp_path / "second" if (tmp_path / "second").mkdir() is None else tmp_path,
        "steady_salary",
        _answer(intent="counterparty_rank", direction="expense", month="2026-10"),
    )
    text = _turn(api, headers, profile, "tiền của mình chảy về ai nhiều nhất thế")["assistant_text"]

    assert "tháng 10/2026" in text and "bạn chi nhiều nhất cho" in text


def _assessment(*, risks, debt=0, income=20_000_000, expense=18_000_000):
    return {
        "risks": [{"code": code, "severity": severity} for code, severity in risks],
        "total_debt_vnd": debt,
        "monthly_income_basis_vnd": income,
        "monthly_expense_basis_vnd": expense,
    }


def test_a_thin_reserve_alone_is_a_priority_not_an_alarm():
    from fintwin.agent.profile_answers import _verdict_sentence

    text = _verdict_sentence(_assessment(risks=[("reserve_below_target", "high")]))

    assert "nghiêm trọng" not in text and "chưa thật sự an toàn" not in text
    assert "không có nợ" in text and "thu nhập đang lớn hơn chi tiêu" in text
    assert "quỹ dự phòng thấp hơn mức tham khảo" in text


def test_spending_above_income_or_costly_debt_is_flagged_as_urgent():
    from fintwin.agent.profile_answers import _verdict_sentence

    deficit = _verdict_sentence(
        _assessment(risks=[("reserve_below_target", "medium")], income=15_000_000, expense=18_000_000)
    )
    costly = _verdict_sentence(
        _assessment(risks=[("high_interest_debt", "high")], debt=30_000_000)
    )

    assert "xử lý sớm" in deficit and "khá ổn" not in deficit
    assert "xử lý sớm" in costly and "khá ổn" not in costly


@pytest.mark.parametrize(
    "text",
    [
        "Tháng trước mình xài hết bao nhiêu tiền vậy?",  # "vậy" folds to "vay" but is a sentence particle
        "toi con tieu duoc bao nhieu tien vay",
    ],
)
def test_the_particle_vay_after_how_much_money_is_not_a_loan_question(text):
    intent = parse_insight_intent(text, as_of=date(2026, 12, 3))

    assert intent is None or intent.focus != "debt"


def test_a_real_loan_question_is_still_a_debt_question():
    for text in ("tiền vay của tôi bao nhiêu", "mình đang vay khoản nào không"):
        intent = parse_insight_intent(text, as_of=date(2026, 12, 3))
        assert intent is not None and intent.focus == "debt"
