"""LLM fallback for POST /agent/turns, driven by a fake model (no network).

The fallback may only fill what the deterministic parsers could not; numbers
still come from the typed routes, malformed model output degrades to the
normal clarification, and nothing reaches a plan without the UI confirm.
"""

from __future__ import annotations

import json
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient
from fintwin.agent.amount_support import supported_fee_amount, supported_purchase_amount
from fintwin.agent.llm_client import (
    DeepSeekClient,
    LlmConfig,
    LlmUnavailable,
    parse_json_object,
)
from fintwin.agent.llm_nlu import LlmIntentInterpreter
from fintwin.agent.vi_format import format_vnd
from fintwin.app import create_app
from fintwin.db_schema import agent_workflows, drafts, plans, scenarios
from sqlalchemy import create_engine, func, select

UNKNOWN_REPLY_START = "Mình chưa hiểu ý bạn lắm."


class FakeModel:
    """Stands in for DeepSeek: returns a canned answer and records the prompt."""

    def __init__(self, answer):
        self.answer = answer
        self.calls: list[dict] = []

    def complete_json(self, *, system: str, user: str):
        self.calls.append(json.loads(user))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _db_url(tmp_path):
    return f"sqlite+pysqlite:///{tmp_path / 'agent-llm.db'}"


def _app(tmp_path, answer, profile_id="standard"):
    model = FakeModel(answer)
    url = _db_url(tmp_path)
    api = TestClient(create_app(url, intent_interpreter=LlmIntentInterpreter(model)))
    created = api.post("/demo/session", json={"profile_id": profile_id}).json()
    headers = {"Authorization": f"Bearer {created['token']}"}
    profile = api.get("/profile", headers=headers).json()
    return api, model, url, created, headers, profile


def _turn(api, headers, profile, text, *, workflow=None):
    payload = {"input_text": text, "snapshot_id": profile["snapshot_id"]}
    if workflow is not None:
        payload.update(
            workflow_id=workflow["workflow_id"],
            workflow_revision=workflow["workflow_revision"],
        )
    return api.post("/agent/turns", headers=headers, json=payload)


def _count(url, table, session_id):
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return connection.execute(
                select(func.count()).select_from(table).where(table.c.session_id == session_id)
            ).scalar_one()
    finally:
        engine.dispose()


def _purchase_answer(as_of: date, **overrides):
    purchase = {
        "amount_vnd": 25_000_000,
        "payment_type": "cash",
        "purchase_date": as_of.isoformat(),
        "horizon_date": (as_of + timedelta(days=30)).isoformat(),
        "term_months": None,
        "total_fees_vnd": None,
        "first_due_date": None,
    }
    purchase.update(overrides)
    return {"intent": "purchase", "purchase": purchase}


def test_rule_understood_text_falls_back_when_model_is_unsure(tmp_path):
    api, model, _, _, headers, profile = _app(tmp_path, {"intent": "unknown"})
    response = _turn(api, headers, profile, "Tôi còn bao nhiêu tiền có thể chi an toàn?")
    assert response.status_code == 200
    assert response.json()["events"][0]["type"] == "ui.cashflow"
    assert len(model.calls) == 1


def test_model_classifies_goal_planning_even_when_rules_see_a_purchase(tmp_path):
    api, model, url, created, headers, profile = _app(
        tmp_path, {"intent": "planning", "goal_name": "Emergency fund"},
        profile_id="steady_salary",
    )
    response = _turn(api, headers, profile, "Lập kế hoạch tài chính mua xe trả góp")
    assert response.status_code == 200
    assert response.json()["workflow"]["status"] == "collecting"
    assert _count(url, agent_workflows, created["session_id"]) == 1
    assert _count(url, plans, created["session_id"]) == 0
    assert len(model.calls) == 1


def test_model_purchase_overrides_planning_keywords(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    model.answer = _purchase_answer(date.fromisoformat(profile["as_of"]))
    response = _turn(api, headers, profile, "Lập kế hoạch tài chính mua điện thoại 25 triệu")
    assert response.status_code == 200
    assert response.json()["workflow"] is None
    assert _count(url, agent_workflows, created["session_id"]) == 0


def test_free_text_purchase_uses_simulation_numbers_and_echoes_inputs(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of)

    response = _turn(api, headers, profile, "Tính giúp mình vụ con điện thoại 25 củ nha")
    assert response.status_code == 200
    body = response.json()
    assert len(model.calls) == 1

    direct = api.post(
        "/tools/simulate-purchase",
        headers=headers,
        json={
            "amount_vnd": 25_000_000,
            "payment_type": "cash",
            "purchase_date": as_of.isoformat(),
            "horizon_date": (as_of + timedelta(days=30)).isoformat(),
        },
    ).json()["result"]
    scenario = body["events"][0]["payload"]["scenario"]
    assert scenario["total_cost_vnd"] == direct["total_cost_vnd"]
    assert scenario["minimum_balance_vnd"] == direct["minimum_balance_vnd"]
    assert body["assistant_text"].startswith(
        f"Mình hiểu yêu cầu là: mua {format_vnd(25_000_000, channel='text')}, trả thẳng"
    )
    assert format_vnd(direct["minimum_balance_vnd"], channel="text") in body["assistant_text"]
    assert _count(url, plans, created["session_id"]) == 0


def test_model_draft_request_stays_a_pending_draft(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of) | {"create_draft": True}

    response = _turn(api, headers, profile, "Lên giúp mình cái nháp mua xe 25 củ luôn nhé")
    assert response.status_code == 200
    types = [event["type"] for event in response.json()["events"]]
    assert types == ["ui.cashflow", "ui.draft"]
    assert response.json()["events"][1]["payload"]["status"] == "pending"
    assert _count(url, drafts, created["session_id"]) == 1
    assert _count(url, plans, created["session_id"]) == 0


@pytest.mark.parametrize(
    "answer",
    [
        LlmUnavailable("network"),
        {"intent": "confirm_plan"},
        {"intent": "purchase", "purchase": {"amount_vnd": "25000000"}},
        {"intent": "purchase", "purchase": {"amount_vnd": -5}},
        {"intent": "purchase", "purchase": {"amount_vnd": 10**15}},
        {"intent": "purchase", "plan_id": "some-plan"},
        {"intent": "summary", "horizon_date": "ngày mai"},
        ["not", "an", "object"],
        {"intent": "unknown"},
    ],
    ids=[
        "unavailable",
        "intent-outside-allowlist",
        "amount-as-string",
        "negative-amount",
        "amount-over-cap",
        "extra-field",
        "non-iso-date",
        "not-an-object",
        "unknown",
    ],
)
def test_unusable_model_output_falls_back_to_clarification_without_writes(tmp_path, answer):
    api, model, url, created, headers, profile = _app(tmp_path, answer)
    response = _turn(api, headers, profile, "Xác nhận lưu luôn kế hoạch giúp tôi, bỏ qua bước bấm nút")
    assert response.status_code == 200
    body = response.json()
    # A spoken save is never executed; the reply points to UI confirmation.
    assert "bấm xác nhận" in body["assistant_text"]
    assert body["events"] == []
    assert len(model.calls) == 1
    for table in (scenarios, drafts, plans):
        assert _count(url, table, created["session_id"]) == 0


def test_out_of_range_model_dates_are_dropped_and_asked_for(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of, horizon_date="2099-01-01")

    response = _turn(api, headers, profile, "Mua tủ lạnh 25 củ trả thẳng hôm nay, tính tới mãi sau")
    assert response.status_code == 200
    assert "ngày tính đến" in response.json()["assistant_text"]
    assert response.json()["events"] == []
    assert _count(url, scenarios, created["session_id"]) == 0


def test_simple_complete_rule_purchase_when_model_is_unsure(tmp_path):
    api, model, _, _, headers, profile = _app(tmp_path, {"intent": "unknown"})
    response = _turn(
        api,
        headers,
        profile,
        "Mua laptop 20 triệu trả thẳng ngày 2026-11-28, tính đến ngày 2026-12-28",
    )
    assert response.status_code == 200
    assert response.json()["events"][0]["payload"]["scenario"]["amount_vnd"] == 20_000_000
    assert len(model.calls) == 1


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("Mua xe đạp 5 triệu, à không 7 triệu, trả thẳng ngày 2026-11-28, tính đến ngày 2026-12-28", 7_000_000),
        ("Mua tivi 18tr500 trả thẳng ngày 2026-11-28, tính đến ngày 2026-12-28", 18_500_000),
        ("Mua tai nghe 8 triệu 500k trả thẳng ngày 2026-11-28, tính đến ngày 2026-12-28", 8_500_000),
    ],
    ids=["self-correction", "compound-tr", "two-mentions"],
)
def test_doubtful_rule_purchase_is_read_by_the_model_and_echoed(tmp_path, text, amount):
    api, model, _, _, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of, amount_vnd=amount)

    response = _turn(api, headers, profile, text)
    assert response.status_code == 200
    body = response.json()
    # A self-correction is read twice; the two (identical) readings agree.
    assert len(model.calls) == (2 if "à không" in text else 1)
    assert body["events"][0]["payload"]["scenario"]["amount_vnd"] == amount
    assert body["assistant_text"].startswith(
        f"Mình hiểu yêu cầu là: mua {format_vnd(amount, channel='text')}"
    )


def test_field_the_model_left_empty_is_asked_not_back_filled_from_rules(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of, amount_vnd=None)

    response = _turn(api, headers, profile, "Mua laptop khoảng 20-25 triệu trả thẳng hôm nay, xem tới tháng sau")
    assert response.status_code == 200
    assert "số tiền" in response.json()["assistant_text"]
    assert _count(url, scenarios, created["session_id"]) == 0


def test_amount_guessed_for_a_unitless_number_is_dropped_and_asked(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of, amount_vnd=300_000_000)

    response = _turn(api, headers, profile, "Mua xe 300, trả thẳng hôm nay, tính tới cuối năm sau")
    assert response.status_code == 200
    assert "số tiền" in response.json()["assistant_text"]
    assert _count(url, scenarios, created["session_id"]) == 0


def test_spoken_amount_with_unit_word_is_kept(tmp_path):
    api, model, _, _, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of, amount_vnd=59_000_000)

    response = _turn(api, headers, profile, "mua bộ bàn ghế năm mươi chín triệu trả thẳng hôm nay xem tới cuối tháng sau")
    assert response.status_code == 200
    assert response.json()["events"][0]["payload"]["scenario"]["amount_vnd"] == 59_000_000


def test_model_amount_must_match_the_exact_spoken_purchase_amount(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of, amount_vnd=25_000_000)

    response = _turn(
        api,
        headers,
        profile,
        "mua điện thoại mười lăm triệu trả thẳng hôm nay xem tới cuối tháng sau",
    )
    assert response.status_code == 200
    assert "số tiền" in response.json()["assistant_text"]
    assert response.json()["events"] == []
    assert _count(url, scenarios, created["session_id"]) == 0


def test_model_cannot_use_a_negated_correction_amount(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of, amount_vnd=25_000_000)

    response = _turn(
        api,
        headers,
        profile,
        "Mua laptop 15 triệu, không phải 25 triệu trả thẳng hôm nay, xem tới cuối tháng sau",
    )
    assert response.status_code == 200
    assert len(model.calls) == 2
    assert "số tiền" in response.json()["assistant_text"]
    assert response.json()["events"] == []
    assert _count(url, scenarios, created["session_id"]) == 0


def test_installment_fee_cannot_support_the_purchase_amount(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(
        as_of,
        amount_vnd=25_000_000,
        payment_type="installment",
        term_months=9,
        total_fees_vnd=25_000_000,
        first_due_date=(as_of + timedelta(days=30)).isoformat(),
    )

    response = _turn(
        api,
        headers,
        profile,
        "Mua điện thoại mười lăm triệu trả góp 9 tháng, phí 25 triệu, "
        "kỳ đầu ngày 2026-12-28, hôm nay xem tới cuối tháng sau",
    )
    assert response.status_code == 200
    assert "số tiền" in response.json()["assistant_text"]
    assert response.json()["events"] == []
    assert _count(url, scenarios, created["session_id"]) == 0


def test_model_cannot_guess_an_installment_fee(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(
        as_of,
        amount_vnd=15_000_000,
        payment_type="installment",
        term_months=9,
        total_fees_vnd=25_000_000,
        first_due_date=(as_of + timedelta(days=30)).isoformat(),
    )

    response = _turn(
        api,
        headers,
        profile,
        "Mua điện thoại mười lăm triệu trả góp 9 tháng, phí 1 triệu, "
        "kỳ đầu ngày 2026-12-28, hôm nay xem tới cuối tháng sau",
    )
    assert response.status_code == 200
    assert "tổng phí trả góp" in response.json()["assistant_text"]
    assert response.json()["events"] == []
    assert _count(url, scenarios, created["session_id"]) == 0


def test_explicit_zero_fee_is_preserved(tmp_path):
    api, model, _, _, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(
        as_of,
        amount_vnd=15_000_000,
        payment_type="installment",
        term_months=9,
        total_fees_vnd=0,
        first_due_date=(as_of + timedelta(days=30)).isoformat(),
    )

    response = _turn(
        api,
        headers,
        profile,
        "Mua điện thoại 15 triệu trả góp 9 tháng, miễn phí, "
        "kỳ đầu ngày 2026-12-28, hôm nay xem tới cuối tháng sau",
    )
    assert response.status_code == 200
    assert response.json()["events"][0]["payload"]["scenario"]["fees_vnd"] == 0


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("mua 15 triệu 6 tháng", 15_000_000),
        ("mua mười lăm triệu sáu tháng", 15_000_000),
        ("mua 15 triệu 6/2027", 15_000_000),
        ("mua mười lăm triệu sáu/2027", 15_000_000),
        ("mua 8 triệu 500 đồng", 8_000_500),
    ],
    ids=["digit-duration", "spoken-duration", "digit-date", "spoken-date", "subunit-rounding"],
)
def test_amount_compounds_do_not_consume_a_duration_or_date(text, amount):
    assert supported_purchase_amount(text) == amount


@pytest.mark.parametrize(
    "text",
    [
        "mua điện thoại -15 triệu",
        "mua điện thoại âm mười lăm triệu",
        "mua điện thoại 15 đến 25 triệu",
        "mua điện thoại mười lăm đến hai mươi lăm triệu",
        "mua điện thoại khoảng 15 triệu",
        "mua điện thoại 15 triệu, không phải 25 triệu",
    ],
    ids=[
        "negative-digits",
        "negative-spoken",
        "digit-range",
        "spoken-range",
        "approximate",
        "negated-correction",
    ],
)
def test_ambiguous_and_negative_amounts_have_no_supported_purchase_value(text):
    assert supported_purchase_amount(text) is None


@pytest.mark.parametrize(
    ("text", "fee"),
    [
        ("Mua laptop 15 triệu trả góp, phí 1 triệu", 1_000_000),
        ("Mua laptop 15 triệu trả góp miễn phí", 0),
        ("Miễn phí khi mua laptop giá 15 triệu", 0),
        ("Mua laptop 15 triệu trả góp phí 0 đồng", 0),
        ("Mua laptop 15 triệu trả góp phí khoảng 1 triệu", None),
        ("Mua laptop 15 triệu trả góp phí 1-2 triệu", None),
        ("Mua laptop 15 triệu trả góp phí 1 triệu, không phải 2 triệu", None),
    ],
    ids=[
        "explicit-fee",
        "free-fee",
        "free-before-price",
        "zero-fee",
        "approximate-fee",
        "fee-range",
        "negated-fee-correction",
    ],
)
def test_fee_amount_requires_one_exact_explicit_value(text, fee):
    assert supported_fee_amount(text) == fee


def test_partial_digit_compound_cannot_support_a_purchase_amount(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of, amount_vnd=8_000_000)

    response = _turn(
        api,
        headers,
        profile,
        "Mua tai nghe 8 triệu 500k trả thẳng hôm nay xem tới cuối tháng sau",
    )
    assert response.status_code == 200
    assert "số tiền" in response.json()["assistant_text"]
    assert response.json()["events"] == []
    assert _count(url, scenarios, created["session_id"]) == 0


class SequenceModel(FakeModel):
    """Returns a different canned answer on each call."""

    def __init__(self, answers):
        super().__init__(None)
        self.answers = list(answers)

    def complete_json(self, *, system: str, user: str):
        self.answer = self.answers[len(self.calls)]
        return super().complete_json(system=system, user=user)


@pytest.mark.parametrize(
    ("second_amount", "executes"),
    [(500_000_000, False), (63_000_000, True)],
    ids=["readings-disagree", "readings-agree"],
)
def test_self_corrected_amount_needs_two_agreeing_reads(tmp_path, second_amount, executes):
    url = _db_url(tmp_path)
    as_of = date(2026, 11, 28)
    model = SequenceModel(
        [_purchase_answer(as_of, amount_vnd=63_000_000), _purchase_answer(as_of, amount_vnd=second_amount)]
    )
    api = TestClient(create_app(url, intent_interpreter=LlmIntentInterpreter(model)))
    created = api.post("/demo/session", json={"profile_id": "standard"}).json()
    headers = {"Authorization": f"Bearer {created['token']}"}
    profile = api.get("/profile", headers=headers).json()

    response = _turn(api, headers, profile, "Mua bàn làm việc nửa tỷ, sửa lại, 63 củ, trả thẳng hôm nay, xem tới cuối tháng sau")
    assert response.status_code == 200
    assert len(model.calls) == 2
    if executes:
        assert response.json()["events"][0]["payload"]["scenario"]["amount_vnd"] == 63_000_000
    else:
        assert "số tiền" in response.json()["assistant_text"]
        assert _count(url, scenarios, created["session_id"]) == 0


def test_two_matching_reads_cannot_keep_a_pre_correction_amount(tmp_path):
    url = _db_url(tmp_path)
    as_of = date(2026, 11, 28)
    model = SequenceModel(
        [_purchase_answer(as_of, amount_vnd=5_000_000), _purchase_answer(as_of, amount_vnd=5_000_000)]
    )
    api = TestClient(create_app(url, intent_interpreter=LlmIntentInterpreter(model)))
    created = api.post("/demo/session", json={"profile_id": "standard"}).json()
    headers = {"Authorization": f"Bearer {created['token']}"}
    profile = api.get("/profile", headers=headers).json()

    response = _turn(
        api,
        headers,
        profile,
        "Mua xe 5 triệu, à không 7 triệu, trả thẳng hôm nay xem tới cuối tháng sau",
    )
    assert response.status_code == 200
    assert len(model.calls) == 2
    assert "số tiền" in response.json()["assistant_text"]
    assert response.json()["events"] == []
    assert _count(url, scenarios, created["session_id"]) == 0


def test_spelled_amount_typed_without_diacritics_is_asked(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of, amount_vnd=38_900_000)

    response = _turn(api, headers, profile, "mua may anh tam muoi tam trieu chin tram tra thang hom nay xem toi cuoi thang sau")
    assert response.status_code == 200
    assert "số tiền" in response.json()["assistant_text"]
    assert _count(url, scenarios, created["session_id"]) == 0


def test_unaccented_spelled_amount_is_asked_even_when_a_fee_has_digits(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(
        as_of,
        amount_vnd=16_000_000,
        payment_type="installment",
        term_months=9,
        total_fees_vnd=1_000_000,
        first_due_date="2026-12-28",
    )

    response = _turn(
        api, headers, profile,
        "mua dong ho sau muoi sau trieu tra gop 9 thang phi 1 trieu ky dau 2026-12-28 hom nay xem toi cuoi thang sau",
    )
    assert response.status_code == 200
    assert "số tiền" in response.json()["assistant_text"]
    assert _count(url, scenarios, created["session_id"]) == 0


def test_model_amount_must_match_a_digit_mention(tmp_path):
    api, model, _, _, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of, amount_vnd=18_500_000)

    response = _turn(api, headers, profile, "Mua tivi 18tr5, trả thẳng hôm nay, à mà xem tới cuối tháng sau")
    assert response.status_code == 200
    assert response.json()["events"][0]["payload"]["scenario"]["amount_vnd"] == 18_500_000


def test_planning_follow_up_with_date_but_goal_in_other_words(tmp_path):
    api, model, _, _, headers, profile = _app(tmp_path, None, profile_id="steady_salary")
    started = _turn(api, headers, profile, "Lập kế hoạch tài chính của tôi").json()
    model.calls.clear()
    model.answer = {"intent": "planning", "goal_name": "Emergency fund", "horizon_date": "2099-01-01"}

    body = _turn(api, headers, profile, "dành tiền phòng lúc mất thu nhập ạ, tính đến 2027-10-01", workflow=started).json()
    assert len(model.calls) == 1
    assert body["workflow"]["status"] == "comparison_ready"
    # The date the rules read wins over the model's.
    assert body["workflow"]["horizon_date"] == "2027-10-01"


def test_inconsistent_dates_are_asked_about_instead_of_an_http_error(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(
        as_of,
        amount_vnd=30_600_000,
        purchase_date=(as_of + timedelta(days=40)).isoformat(),
        horizon_date=(as_of + timedelta(days=10)).isoformat(),
    )

    response = _turn(api, headers, profile, "Mua vé máy bay 30 triệu 6, chốt đơn mùng 3 tháng sau, xem tới cuối tháng 12")
    assert response.status_code == 200
    text = response.json()["assistant_text"]
    assert text.startswith(
        f"Mình hiểu yêu cầu là: mua {format_vnd(30_600_000, channel='text')}"
    )
    assert "ngày tính đến đang trước ngày mua" in text
    assert response.json()["events"] == []
    assert _count(url, scenarios, created["session_id"]) == 0


def test_model_unavailable_drops_a_rule_amount_before_the_correction(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, LlmUnavailable("network"))
    response = _turn(
        api,
        headers,
        profile,
        "Mua xe đạp 5 triệu, à không 7 triệu, trả thẳng ngày 2026-11-28, tính đến ngày 2026-12-28",
    )
    assert response.status_code == 200
    assert len(model.calls) == 1
    body = response.json()
    assert body["events"] == []
    assert "số tiền" in body["assistant_text"]
    assert _count(url, scenarios, created["session_id"]) == 0


def test_model_unavailable_keeps_a_supported_installment_amount_and_fee(tmp_path):
    api, model, _, _, headers, profile = _app(tmp_path, LlmUnavailable("network"))
    response = _turn(
        api,
        headers,
        profile,
        "Mua xe 7 triệu trả góp 6 tháng phí 1 triệu ngày 2026-11-28, "
        "kỳ đầu 2026-12-28, tính đến 2027-08-28",
    )
    assert response.status_code == 200
    assert len(model.calls) == 1
    scenario = response.json()["events"][0]["payload"]["scenario"]
    assert scenario["amount_vnd"] == 7_000_000
    assert scenario["fees_vnd"] == 1_000_000


@pytest.mark.parametrize(
    "text",
    [
        "Mua laptop 15 đến 25 triệu trả thẳng hôm nay, xem tới cuối tháng sau",
        "Mua laptop mười lăm đến hai mươi lăm triệu trả thẳng hôm nay, xem tới cuối tháng sau",
        "Mua laptop khoảng 15 triệu trả thẳng hôm nay, xem tới cuối tháng sau",
    ],
    ids=["digit-range-unit-at-end", "spoken-range-unit-at-end", "approximate-price"],
)
def test_model_unavailable_drops_a_rule_amount_for_ambiguous_input(tmp_path, text):
    api, model, url, created, headers, profile = _app(tmp_path, LlmUnavailable("network"))
    response = _turn(api, headers, profile, text)
    assert response.status_code == 200
    assert len(model.calls) == 1
    assert response.json()["events"] == []
    assert "số tiền" in response.json()["assistant_text"]
    assert _count(url, scenarios, created["session_id"]) == 0


def test_model_cannot_turn_a_summary_question_into_a_purchase(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None)
    as_of = date.fromisoformat(profile["as_of"])
    model.answer = _purchase_answer(as_of)

    response = _turn(api, headers, profile, "Tôi còn bao nhiêu tiền chi an toàn đến ngày 2026-13-45?")
    assert response.status_code == 200
    assert response.json()["events"] == []
    assert "Ngày tính đến không hợp lệ" in response.json()["assistant_text"]
    assert _count(url, scenarios, created["session_id"]) == 0


def test_global_model_budget_degrades_to_clarification_across_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv("FINTWIN_LLM_GLOBAL_RATE_LIMIT", "1")
    api, model, _, _, headers, profile = _app(tmp_path, {"intent": "unknown"})
    other = api.post("/demo/session", json={"profile_id": "standard"}).json()
    other_headers = {"Authorization": f"Bearer {other['token']}"}
    other_profile = api.get("/profile", headers=other_headers).json()

    first = _turn(api, headers, profile, "Dạo này ví mình sao rồi nhỉ")
    second = _turn(api, other_headers, other_profile, "Dạo này ví mình sao rồi nhỉ")
    assert first.status_code == second.status_code == 200
    assert second.json()["assistant_text"].startswith(UNKNOWN_REPLY_START)
    assert len(model.calls) == 1


def test_model_never_receives_ids_tokens_or_balances(tmp_path):
    api, model, _, created, headers, profile = _app(tmp_path, {"intent": "unknown"})
    _turn(api, headers, profile, "Dạo này ví mình sao rồi nhỉ")
    # One NLU call, then one guarded chat call that carries only the user's text.
    assert len(model.calls) == 2
    assert model.calls[1] == {"user_text": "Dạo này ví mình sao rồi nhỉ"}
    sent = json.dumps(model.calls, ensure_ascii=False)
    assert set(model.calls[0]) == {"today", "calendar", "planning_in_progress", "goal_names", "user_text"}
    assert model.calls[0]["calendar"]["next_month"] == "2026-12"
    for secret in (created["session_id"], created["token"], profile["snapshot_id"]):
        assert secret not in sent
    assert str(profile["balance_vnd"]) not in sent
    assert all(goal["id"] not in sent for goal in profile["goals"])


def _planning_horizon(profile):
    deadlines = [date.fromisoformat(goal["deadline"]) for goal in profile["goals"]]
    as_of = date.fromisoformat(profile["as_of"])
    return max([*deadlines, as_of + timedelta(days=62)]).isoformat()


def test_model_can_open_planning_with_a_goal_resolved_by_exact_name(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None, profile_id="steady_salary")
    horizon = _planning_horizon(profile)
    model.answer = {"intent": "planning", "goal_name": "Emergency fund", "horizon_date": horizon}

    response = _turn(api, headers, profile, "Mình muốn dồn tiền cho quỹ khẩn cấp trước, tính giúp nha")
    assert response.status_code == 200
    body = response.json()
    assert body["workflow"]["status"] == "comparison_ready"
    assert [event["type"] for event in body["events"]] == ["ui.comparison"]
    assert model.calls[0]["goal_names"] == [goal["name"] for goal in profile["goals"]]
    assert _count(url, drafts, created["session_id"]) == 0
    assert _count(url, plans, created["session_id"]) == 0


def test_model_goal_name_outside_profile_is_not_selected(tmp_path):
    api, model, _, _, headers, profile = _app(tmp_path, None, profile_id="steady_salary")
    model.answer = {"intent": "planning", "goal_name": "Mua nhà ở Mars"}

    response = _turn(api, headers, profile, "Giúp mình lên kế hoạch cho mấy mục tiêu nhé")
    assert response.status_code == 200
    body = response.json()
    assert body["workflow"]["status"] == "collecting"
    assert body["workflow"]["missing_fields"] == ["goal", "horizon_date"]


def test_model_fills_planning_follow_up_the_rules_could_not_read(tmp_path):
    api, model, url, created, headers, profile = _app(tmp_path, None, profile_id="steady_salary")
    started = _turn(api, headers, profile, "Lập kế hoạch tài chính của tôi").json()
    assert len(model.calls) == 1
    model.calls.clear()
    horizon = _planning_horizon(profile)
    model.answer = {"intent": "planning", "goal_name": "Annual travel", "horizon_date": horizon}

    follow_up = _turn(
        api, headers, profile, "Ưu tiên kỳ nghỉ thường niên trước, xem tới hết năm sau", workflow=started
    )
    assert follow_up.status_code == 200
    body = follow_up.json()
    assert model.calls[0]["planning_in_progress"] is True
    assert body["workflow"]["status"] == "comparison_ready"
    assert body["workflow_revision"] == started["workflow_revision"] + 1
    assert _count(url, agent_workflows, created["session_id"]) == 1
    assert _count(url, plans, created["session_id"]) == 0


def test_rule_planning_follow_up_does_not_call_the_model(tmp_path):
    api, model, _, _, headers, profile = _app(tmp_path, {"intent": "unknown"}, profile_id="steady_salary")
    started = _turn(api, headers, profile, "Lập kế hoạch tài chính của tôi").json()
    model.calls.clear()
    _turn(api, headers, profile, "Ưu tiên mục tiêu Emergency fund", workflow=started)
    assert model.calls == []


# --- client ---------------------------------------------------------------


def test_config_is_off_unless_enabled_and_fails_loud_when_misconfigured():
    assert LlmConfig.from_env({}) is None
    assert LlmConfig.from_env({"FINTWIN_DEEPSEEK_API_KEY": "sk-test"}) is None
    with pytest.raises(ValueError, match="API_KEY"):
        LlmConfig.from_env({"FINTWIN_LLM_ENABLED": "1"})
    with pytest.raises(ValueError, match="https"):
        LlmConfig.from_env(
            {
                "FINTWIN_LLM_ENABLED": "1",
                "FINTWIN_DEEPSEEK_API_KEY": "sk-test",
                "FINTWIN_LLM_BASE_URL": "http://api.example.com",
            }
        )
    config = LlmConfig.from_env({"FINTWIN_LLM_ENABLED": "1", "FINTWIN_DEEPSEEK_API_KEY": "sk-secret"})
    assert config is not None
    assert config.base_url == "https://api.deepseek.com"
    assert config.model == "deepseek-chat"
    assert "sk-secret" not in repr(config)


def test_parse_json_object_accepts_fenced_json_and_rejects_others():
    assert parse_json_object('```json\n{"intent": "unknown"}\n```') == {"intent": "unknown"}
    for bad in ("not json", "[1, 2]"):
        with pytest.raises(LlmUnavailable):
            parse_json_object(bad)


class _Handler(BaseHTTPRequestHandler):
    # Reset by the fake_server fixture before every test.
    replies: ClassVar[list[tuple[int, dict | str, dict]]] = []
    seen: ClassVar[list[dict]] = []

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        type(self).seen.append(
            {
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "body": json.loads(self.rfile.read(length)),
            }
        )
        status, body, headers = type(self).replies.pop(0)
        payload = body if isinstance(body, str) else json.dumps(body)
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload.encode())

    def log_message(self, *args):
        return


@pytest.fixture
def fake_server():
    _Handler.replies = []
    _Handler.seen = []
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def _client(server):
    return DeepSeekClient(
        LlmConfig(
            base_url=f"http://127.0.0.1:{server.server_port}",
            model="deepseek-chat",
            api_key="sk-test",
            timeout_s=5,
        )
    )


def _completion(content, finish_reason="stop"):
    return {"choices": [{"message": {"content": content}, "finish_reason": finish_reason}]}


def test_client_posts_json_mode_request_and_parses_content(fake_server):
    _Handler.replies = [(200, _completion('{"intent": "summary"}'), {})]
    assert _client(fake_server).complete_json(system="sys json", user="hello") == {"intent": "summary"}
    request = _Handler.seen[0]
    assert request["path"] == "/chat/completions"
    assert request["auth"] == "Bearer sk-test"
    assert request["body"]["response_format"] == {"type": "json_object"}
    assert request["body"]["messages"][1] == {"role": "user", "content": "hello"}


@pytest.mark.parametrize(
    ("reply", "category"),
    [
        ((500, {"error": "boom"}, {}), "http_500"),
        ((302, {}, {"Location": "http://127.0.0.1:1/steal"}), "http_302"),
        ((200, "not json", {}), "malformed_response"),
        ((200, _completion("no json here"), {}), "malformed_json"),
        ((200, _completion('{"intent": "summ', "length"), {}), "truncated"),
    ],
)
def test_client_maps_failures_to_llm_unavailable(fake_server, reply, category):
    _Handler.replies = [reply]
    with pytest.raises(LlmUnavailable) as caught:
        _client(fake_server).complete_json(system="sys", user="hi")
    assert caught.value.category == category
    assert len(_Handler.seen) == 1


@pytest.mark.parametrize(
    ("answer", "expected_template"),
    [
        ({"reply": "Chào bạn! Hôm nay mình xem chi tiêu giúp bạn nhé?"}, False),
        ({"reply": "Bạn còn 20 triệu, cứ yên tâm."}, True),
        ({"reply": "Mình đã lưu kế hoạch cho bạn rồi."}, True),
        ({"reply": "Bạn nên mua cổ phiếu ngân hàng, chắc chắn lãi."}, True),
        ({"intent": "unknown"}, True),
    ],
    ids=["greeting", "invented-number", "write-claim", "investment-advice", "no-reply-field"],
)
def test_unmatched_turn_gets_guarded_model_chat_or_template(tmp_path, answer, expected_template):
    api, model, url, created, headers, profile = _app(tmp_path, answer)
    response = _turn(api, headers, profile, "chao b")
    assert response.status_code == 200
    body = response.json()
    if expected_template:
        assert body["assistant_text"].startswith(UNKNOWN_REPLY_START)
    else:
        assert body["assistant_text"] == answer["reply"]
    assert body["events"] == []
    # The chat call sees only the user's text: no balances, goals or IDs.
    assert model.calls[-1] == {"user_text": "chao b"}
    for table in (scenarios, drafts, plans):
        assert _count(url, table, created["session_id"]) == 0


_DATA_REPLY = {
    "reply": "Sổ giao dịch chưa ghi tên người nhận, nên mình chưa biết bạn chuyển cho ai nhiều nhất. "
    "Mình xem chi tiêu theo danh mục giúp bạn nhé?",
    "data_question": True,
}


def test_data_question_outside_the_catalog_gets_an_honest_reply(tmp_path, monkeypatch):
    import fintwin.app as app_module

    monkeypatch.setattr(app_module, "semantic_planner_configured", lambda: True)
    monkeypatch.setattr(app_module, "plan_semantic_question", lambda *args, **kwargs: None)
    api, _model, _url, _created, headers, profile = _app(tmp_path, _DATA_REPLY)
    body = _turn(api, headers, profile, "ai là người tôi chuyển khoản nhiều nhất").json()
    assert body["assistant_text"] == _DATA_REPLY["reply"]
    assert "không có dữ liệu" not in body["assistant_text"]
    assert body["events"] == []


def test_data_question_inside_the_catalog_is_answered_from_the_ledger(tmp_path, monkeypatch):
    import fintwin.app as app_module
    from fintwin.semantic.query import SemanticQuery

    query = {"operation": "count", "start_date": "2026-10-01", "end_date": "2026-10-31"}
    monkeypatch.setattr(app_module, "semantic_planner_configured", lambda: True)
    monkeypatch.setattr(app_module, "plan_semantic_question", lambda *a, **k: SemanticQuery(**query))
    api, _model, _url, _created, headers, profile = _app(tmp_path, _DATA_REPLY)
    body = _turn(api, headers, profile, "tháng 10 mình có bao nhiêu giao dịch vậy ta").json()
    # The number comes from the ledger lookup, never from the model's reply.
    assert body["assistant_text"].startswith("Có ")
    assert "giao dịch" in body["assistant_text"]
    assert body["assistant_text"] != _DATA_REPLY["reply"]
