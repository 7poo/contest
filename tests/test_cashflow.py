"""Cash-flow stability: figures come from the server, the model only phrases them behind the guard.

Hand-computed fixtures for the pure math, then the composer contract (an accepted draft shows the
server's figures; any unsafe draft, or no model, serves the fixed template), then the API route.
"""

from __future__ import annotations

import json
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient
from fintwin.agent.cashflow_answers import (
    NOT_ENOUGH_DATA,
    cashflow_facts,
    cashflow_reply,
    cashflow_template,
)
from fintwin.agent.llm_nlu import LlmIntentInterpreter
from fintwin.app import create_app
from fintwin.cashflow import cashflow_stability

AS_OF = date(2026, 12, 3)


def _months(*rows):
    return [(f"2026-{index:02d}", income, expense) for index, (income, expense) in enumerate(rows, start=5)]


def test_identical_months_are_steady_with_the_average_and_zero_swing():
    result = cashflow_stability(_months((20_000_000, 18_000_000)) * 3)

    assert result["verdict"] == "steady"
    assert result["avg_net_vnd"] == 2_000_000
    assert result["income_swing_vnd"] == 0 and result["expense_swing_vnd"] == 0
    assert result["shortfall_months"] == 0


def test_a_month_that_spends_more_than_it_earns_is_a_shortfall_and_names_the_worst_month():
    # Net: +2M, -3M, +2M. Worst is the second month; the average net is (2 - 3 + 2) / 3 = 0.333M.
    result = cashflow_stability(
        _months((20_000_000, 18_000_000), (20_000_000, 23_000_000), (20_000_000, 18_000_000))
    )

    assert result["verdict"] == "shortfall"
    assert result["shortfall_months"] == 1
    assert result["worst_month"] == "2026-06" and result["worst_net_vnd"] == -3_000_000
    assert result["avg_net_vnd"] == 333_333


def test_a_wide_income_swing_is_uneven_even_when_every_month_is_positive():
    # Income 10M / 30M around a 20M average is a 100% swing; spending is flat at 5M.
    result = cashflow_stability(_months((10_000_000, 5_000_000), (30_000_000, 5_000_000)))

    assert result["verdict"] == "uneven"
    assert result["income_swing_bp"] == 10_000
    assert result["shortfall_months"] == 0


def test_a_moderate_swing_is_fairly_steady():
    # Spending 18M and 21M: the 3M swing is 3M / 19.5M, about 15.4% of the average, above 15% and under 35%.
    result = cashflow_stability(_months((25_000_000, 18_000_000), (25_000_000, 21_000_000)))

    assert result["expense_swing_bp"] == 1_538
    assert result["verdict"] == "fairly_steady"


@pytest.mark.parametrize(
    ("income", "expense", "share_bp", "saving_bp", "level"),
    [
        (20_000_000, 10_000_000, 5_000, 5_000, "comfortable"),
        (20_000_000, 14_000_000, 7_000, 3_000, "tight"),  # exactly at the comfortable limit
        (20_000_000, 18_000_000, 9_000, 1_000, "tight"),
        (20_000_000, 20_000_000, 10_000, 0, "overspending"),
        (20_000_000, 22_000_000, 11_000, 0, "overspending"),  # nothing left to save, never negative
    ],
)
def test_the_share_of_income_spent_sets_the_spending_level(income, expense, share_bp, saving_bp, level):
    result = cashflow_stability(_months((income, expense)) * 2)

    assert (result["expense_share_bp"], result["saving_share_bp"], result["spending_level"]) == (
        share_bp,
        saving_bp,
        level,
    )


def test_fewer_than_two_months_is_not_enough_to_judge():
    assert cashflow_stability([])["verdict"] == "insufficient_data"
    assert cashflow_stability(_months((20_000_000, 18_000_000)))["verdict"] == "insufficient_data"


def test_averages_round_half_up_on_integer_vnd():
    result = cashflow_stability(_months((10_000_001, 5_000_000), (10_000_000, 5_000_000)))

    assert result["avg_income_vnd"] == 10_000_001  # 10,000,000.5 rounds up


def _stability(rows=None):
    return cashflow_stability(_months(*(rows or [(20_000_000, 18_000_000)] * 3)))


def test_the_fixed_template_leads_with_the_verdict_and_stays_on_cash_flow():
    steady = cashflow_template(_stability())
    shortfall = cashflow_template(_stability([(20_000_000, 18_000_000), (20_000_000, 23_000_000)]))

    assert steady.startswith("Dòng tiền của bạn đang ổn định")
    assert "20.000.000 đồng" in steady and "2.000.000 đồng" in steady
    assert shortfall.startswith("Dòng tiền của bạn chưa thật ổn định")
    assert "tháng 06/2026" in shortfall and "3.000.000 đồng" in shortfall
    assert "Chi tiêu chiếm 90% thu nhập, chỉ còn khoảng 10% để dành." in steady
    assert "tức là không còn dư để dành" in cashflow_template(
        _stability([(20_000_000, 22_000_000), (20_000_000, 22_000_000)])
    )
    for text in (steady, shortfall):
        assert "quỹ dự phòng" not in text.lower() and "nghiêm trọng" not in text


def _reply(draft, stability=None, user_text="dòng tiền của tôi có ổn định không"):
    asked = []

    def ask(system, user):
        asked.append(user)
        return None if draft is None else {"reply": draft}

    text = cashflow_reply(
        stability or _stability(),
        user_text=user_text,
        snapshot_id="snap_1",
        turn_id=1,
        as_of=AS_OF,
        ask=ask,
    )
    return text, asked


def test_an_accepted_draft_shows_the_server_figures_not_the_models():
    text, _ = _reply("Khá ổn: thu nhập trung bình mỗi tháng {{f1}}, chi tiêu trung bình mỗi tháng {{f2}}.")

    assert text.startswith("Khá ổn: thu nhập trung bình mỗi tháng 20.000.000 đồng")
    assert "chi tiêu trung bình mỗi tháng 18.000.000 đồng" in text


@pytest.mark.parametrize(
    "draft",
    [
        "Dòng tiền ổn, mỗi tháng dư 2.000.000 đồng.",  # a number typed by the model
        "Dòng tiền ổn trong ba tháng qua.",  # a spelled-out count
        "Thu nhập mỗi tháng {{f77}}.",  # a placeholder that is not a fact
        "Mình đã lưu mục tiêu cho bạn, thu nhập {{f1}}.",  # claims a write that never happened
        "Dòng tiền ổn. Bạn nên mua cổ phiếu để lợi nhuận cao hơn.",  # investment advice
    ],
)
def test_an_unsafe_draft_is_replaced_by_the_fixed_template(draft):
    text, _ = _reply(draft)

    assert text.startswith(cashflow_template(_stability()))


def test_without_a_model_the_fixed_template_is_served():
    text, _ = _reply(None)

    assert text.startswith(cashflow_template(_stability()))


def test_the_model_is_never_sent_an_amount():
    _, asked = _reply("Ổn. {{f1}}")

    payload = json.loads(asked[0])
    sent = json.dumps(payload["facts"], ensure_ascii=False) + payload["meaning"] + payload["verdict"]
    assert not re.search(r"\d{4,}", sent)  # no amount, only labels and ids like "f1"
    assert {"id": "f1", "label": "thu nhập trung bình mỗi tháng"} in payload["facts"]


def test_the_shortfall_facts_carry_the_worst_month_and_its_gap():
    stability = _stability([(20_000_000, 18_000_000), (20_000_000, 23_000_000)])
    facts = cashflow_facts(stability, snapshot_id="snap_1", turn_id=1)

    assert facts["f4"].value == "2 tháng gần nhất" and facts["f5"].value == "1 tháng"
    assert facts["f8"].value == "tháng 06/2026"
    assert facts["f3"].value == -500_000  # average net is -0.5M and keeps its sign
    assert facts["f3"].role == "net_cashflow" and "âm là chi vượt thu" in facts["f3"].label
    assert facts["f9"].value == -3_000_000 and facts["f9"].role == "net_cashflow"


def test_the_spending_share_is_a_server_fact_rendered_as_a_percentage():
    text, asked = _reply("Thu nhập trung bình mỗi tháng {{f1}}.")

    assert text.startswith("Thu nhập trung bình mỗi tháng 20.000.000 đồng.")
    assert "Chi tiêu chiếm 90% thu nhập, chỉ còn khoảng 10% để dành." in text
    assert not {'f10', 'f11'} & {fact['id'] for fact in json.loads(asked[0])['facts']}


@pytest.mark.parametrize('draft', [
    'Phần còn lại chỉ chiếm {{f10}} thu nhập.',
    'Chi tiêu chiếm {{f11}} thu nhập.',
    'Phần còn lại chiếm 90% thu nhập.',
])
def test_correct_percentage_with_wrong_meaning_is_replaced_by_server_sentence(draft):
    text, _ = _reply(draft, user_text='Mình chi 90% thu nhập, còn lại thế nào?')

    assert text.startswith(cashflow_template(_stability()))
    assert 'Chi tiêu chiếm 90% thu nhập, chỉ còn khoảng 10% để dành.' in text
    assert 'Phần còn lại' not in text


def test_not_enough_months_says_so_without_calling_the_model():
    text, asked = _reply("Ổn.", cashflow_stability(_months((20_000_000, 18_000_000))))

    assert text.startswith(NOT_ENOUGH_DATA) and asked == []


# ---- through the API -------------------------------------------------------------------------


class FakeModel:
    def __init__(self, reply):
        self.reply = reply
        self.drafts = 0

    def complete_json(self, *, system, user):
        if "verdict" in json.loads(user):
            self.drafts += 1
            return {"reply": self.reply}
        return {"intent": "unknown"}


def _api(tmp_path, reply):
    model = FakeModel(reply)
    api = TestClient(
        create_app(f"sqlite+pysqlite:///{tmp_path / 'cashflow.db'}", intent_interpreter=LlmIntentInterpreter(model))
    )
    created = api.post("/demo/session", json={"profile_id": "standard"}).json()
    headers = {"Authorization": f"Bearer {created['token']}"}
    profile = api.get("/profile", headers=headers).json()
    return api, model, headers, profile


def _say(api, headers, profile, text):
    response = api.post(
        "/agent/turns", headers=headers, json={"input_text": text, "snapshot_id": profile["snapshot_id"]}
    )
    assert response.status_code == 200, response.text
    return response.json()["assistant_text"]


@pytest.mark.parametrize(
    "question",
    [
        "dòng tiền của tôi có ổn dịnh không",
        "hiện tại dòng tiền có ổn định không",
        "thu nhập của tôi có đều không",
        "tháng nào mình chi nhiều hơn thu",
        "tôi chi tiêu có quá đà khong",
        "mình có tiêu hoang không",
    ],
)
def test_a_cash_flow_question_is_answered_about_cash_flow_not_with_the_profile_overview(tmp_path, question):
    api, _, headers, profile = _api(tmp_path, None)

    text = _say(api, headers, profile, question)

    assert text.startswith("Dòng tiền của bạn đang ổn định")
    assert "quỹ dự phòng" not in text.lower() and "tài sản ròng" not in text.lower()


def test_the_models_phrasing_is_used_when_it_passes_the_guard(tmp_path):
    api, model, headers, profile = _api(
        tmp_path, "Khá đều: tháng nào cũng còn dư {{f3}}, thu nhập trung bình mỗi tháng {{f1}}."
    )

    text = _say(api, headers, profile, "dòng tiền của tôi có ổn định không")

    assert model.drafts == 1
    assert text.startswith("Khá đều: tháng nào cũng còn dư 2.000.000 đồng")
    assert "thu nhập trung bình mỗi tháng 20.000.000 đồng" in text


def test_an_unsafe_model_phrasing_falls_back_to_the_template_through_the_api(tmp_path):
    api, model, headers, profile = _api(tmp_path, "Ổn lắm, mỗi tháng dư 9.999.999 đồng.")

    text = _say(api, headers, profile, "dòng tiền của tôi có ổn định không")

    assert model.drafts == 1
    assert "9.999.999" not in text and text.startswith("Dòng tiền của bạn đang ổn định")


def test_a_purchase_question_about_cash_flow_still_goes_to_goal_advice(tmp_path):
    api, _, headers, profile = _api(tmp_path, None)

    text = _say(api, headers, profile, "mua xe honda 60 triệu, làm sao để dòng tiền ổn định")

    assert text.startswith("Kết luận:")
