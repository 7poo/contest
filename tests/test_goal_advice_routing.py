"""Goal advice is read by the model first; the rule reading is only a fallback and never swallows a write.

A fake model stands in for DeepSeek. The checks are about routing: which answer a sentence gets, that
a saved-goal request is not turned into advice, that a stated term is never invented or defaulted, and
that advice never writes a draft, plan, scenario or profile change.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from fintwin.agent.llm_client import LlmUnavailable
from fintwin.agent.llm_nlu import LlmIntentInterpreter
from fintwin.app import create_app
from fintwin.db_schema import drafts, plans, profile_context_drafts, scenarios
from sqlalchemy import create_engine, func, select

QUESTION = "mua xe honda 60 triệu, làm sao để dòng tiền mạnh"


class FakeModel:
    def __init__(self, answer):
        self.answer = answer
        self.calls: list[dict] = []

    def complete_json(self, *, system: str, user: str):
        self.calls.append(json.loads(user))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _env(tmp_path, answer):
    model = FakeModel(answer)
    url = f"sqlite+pysqlite:///{tmp_path / 'advice-routing.db'}"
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
                connection.execute(
                    select(func.count()).select_from(table).where(table.c.session_id == session_id)
                ).scalar_one()
                for table in (drafts, plans, scenarios, profile_context_drafts)
            )
    finally:
        engine.dispose()


def _advice(amount=60_000_000, months=None):
    answer = {"intent": "goal_advice", "purchase": {"amount_vnd": amount}}
    if months is not None:
        answer["target_months"] = months
    return answer


def test_the_model_is_consulted_and_its_advice_reading_is_served(tmp_path):
    api, model, url, session_id, headers, profile = _env(tmp_path, _advice())

    text = _say(api, headers, profile, QUESTION)

    assert text.startswith("Kết luận:")
    assert len(model.calls) == 1  # the rule reading did not bypass the model
    assert _writes(url, session_id) == 0


def test_a_paraphrase_the_rules_miss_is_understood_through_the_model(tmp_path):
    api, model, url, session_id, headers, profile = _env(tmp_path, _advice())

    text = _say(api, headers, profile, "muốn sắm xe máy 60tr thì tài chính mình có gánh nổi không")

    assert len(model.calls) == 1
    assert text.startswith("Kết luận:")
    assert "so sánh hai phương án" not in text  # not the purchase-comparison template
    assert _writes(url, session_id) == 0


def test_advice_still_works_when_the_model_is_unavailable(tmp_path):
    api, _, url, session_id, headers, profile = _env(tmp_path, LlmUnavailable("down"))

    text = _say(api, headers, profile, QUESTION)

    assert text.startswith("Kết luận:")
    assert _writes(url, session_id) == 0


@pytest.mark.parametrize(
    "text",
    [
        "mục tiêu mua xe 60 triệu, làm sao để lưu vào hồ sơ",
        "tư vấn rồi lưu giúp tôi mục tiêu mua xe 60 triệu, làm sao để dòng tiền mạnh",
    ],
)
def test_a_request_to_save_a_goal_is_never_answered_as_advice(tmp_path, text):
    api, _, url, session_id, headers, profile = _env(
        tmp_path, {"intent": "ui_only", "ui_action": "profile_edit"}
    )

    reply = _say(api, headers, profile, text)

    assert not reply.startswith("Kết luận:")
    assert _writes(url, session_id) == 0  # nothing is saved by voice or text; the UI owns the write


def test_the_model_may_take_a_save_request_back_from_the_rule_fallback(tmp_path):
    # Even if the strict rules would read this as advice, a model "ui_only" reading wins.
    api, _, _, _, headers, profile = _env(tmp_path, {"intent": "ui_only", "ui_action": "profile_edit"})

    reply = _say(api, headers, profile, QUESTION)

    assert not reply.startswith("Kết luận:")


def test_a_model_purchase_reading_does_not_turn_a_rule_advice_question_into_a_scenario(tmp_path):
    api, _, url, session_id, headers, profile = _env(
        tmp_path, {"intent": "purchase", "purchase": {"amount_vnd": 60_000_000}}
    )

    text = _say(api, headers, profile, QUESTION)

    assert text.startswith("Kết luận:")
    assert _writes(url, session_id) == 0


def test_advice_without_an_amount_asks_for_the_price_once_and_writes_nothing(tmp_path):
    api, _, url, session_id, headers, profile = _env(tmp_path, {"intent": "goal_advice"})

    text = _say(api, headers, profile, "xe hơi căng nhỉ, mình nên chuẩn bị ra sao")

    assert "số tiền" in text and text.count("?") == 0 and not text.startswith("Kết luận:")
    assert _writes(url, session_id) == 0


def test_a_stated_term_is_used(tmp_path):
    api, _, _, _, headers, profile = _env(tmp_path, _advice(months=18))

    assert "Muốn xong trong 18 tháng" in _say(api, headers, profile, QUESTION + " trong 18 tháng")


def test_an_out_of_range_term_is_asked_about_not_defaulted(tmp_path):
    api, _, _, _, headers, profile = _env(tmp_path, _advice(months=121))

    text = _say(api, headers, profile, QUESTION + " trong 121 tháng")

    assert "ngoài khoảng 1 đến 120 tháng" in text
    assert "Muốn xong trong" not in text


def test_a_term_the_user_never_said_is_dropped_not_defaulted(tmp_path):
    # The model invents "12" although the sentence has no duration; the server ignores it.
    api, _, _, _, headers, profile = _env(tmp_path, _advice(months=12))

    text = _say(api, headers, profile, QUESTION)

    assert "Muốn xong trong" not in text
    assert "Bạn muốn hoàn thành trong bao lâu" in text


@pytest.mark.parametrize(
    "scenario",
    [
        {"purchase": {"amount_vnd": 49_000_000, "payment_type": "cash"}},
        {"purchase": {"amount_vnd": 49_000_000}, "horizon_date": "2027-03-15"},
        {"purchase": {"amount_vnd": 49_000_000, "term_months": 12}},
        {"purchase": {"amount_vnd": 49_000_000}, "defer_date": "2026-12-20"},
    ],
)
def test_a_model_advice_reading_that_carries_a_purchase_scenario_is_a_purchase(scenario):
    from datetime import date

    from fintwin.agent.llm_nlu import LlmUnderstanding, to_interpretation

    understanding = LlmUnderstanding.model_validate({"intent": "goal_advice", **scenario})

    interpretation = to_interpretation(understanding, as_of=date(2026, 12, 3))

    assert interpretation is not None and interpretation.intent.kind == "purchase"


def test_a_model_advice_reading_with_only_an_amount_stays_advice():
    from datetime import date

    from fintwin.agent.llm_nlu import LlmUnderstanding, to_interpretation

    understanding = LlmUnderstanding.model_validate(
        {"intent": "goal_advice", "purchase": {"amount_vnd": 60_000_000}, "target_months": 18}
    )

    interpretation = to_interpretation(understanding, as_of=date(2026, 12, 3))

    assert interpretation is not None and interpretation.intent.kind == "goal_advice"
