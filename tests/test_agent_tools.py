"""Read-tool intents of POST /agent/turns: metrics, forecasts, profile,
payment comparison and UI-only write requests.

Every number in a reply must be the typed tool's own result, a read never
writes, a comparison stores only scenarios (never a draft or plan), and a
write request is sent to its UI flow instead of being performed.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from fintwin.agent.amount_support import supported_purchase_amount
from fintwin.agent.insights import has_compare_cue, parse_insight_intent
from fintwin.agent.llm_nlu import LlmIntentInterpreter
from fintwin.agent.vi_format import format_vnd
from fintwin.app import create_app
from fintwin.db_schema import drafts, plans, scenarios
from sqlalchemy import create_engine, func, select

AS_OF = date(2026, 11, 28)


class FakeModel:
    def __init__(self, answer):
        self.answer = answer
        self.calls = 0

    def complete_json(self, *, system: str, user: str):
        self.calls += 1
        return self.answer


def _answer(**fields):
    base = {
        "intent": "unknown",
        "horizon_date": None,
        "month": None,
        "purchase": None,
        "create_draft": False,
        "goal_name": None,
        "draft_option": None,
    }
    base.update(fields)
    return base


def _setup(tmp_path, answer=None, profile_id="steady_salary"):
    model = FakeModel(answer) if answer is not None else None
    url = f"sqlite+pysqlite:///{tmp_path / 'agent-tools.db'}"
    interpreter = LlmIntentInterpreter(model) if model is not None else None
    api = TestClient(create_app(url, intent_interpreter=interpreter))
    created = api.post("/demo/session", json={"profile_id": profile_id}).json()
    headers = {"Authorization": f"Bearer {created['token']}"}
    profile = api.get("/profile", headers=headers).json()
    return api, model, url, created["session_id"], headers, profile


def _turn(api, headers, profile, text):
    response = api.post(
        "/agent/turns", headers=headers, json={"input_text": text, "snapshot_id": profile["snapshot_id"]}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _count(url, table, session_id):
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return connection.execute(
                select(func.count()).select_from(table).where(table.c.session_id == session_id)
            ).scalar_one()
    finally:
        engine.dispose()


def _metric(api, headers, **body):
    return api.post("/tools/query-metric", headers=headers, json={"source": "ledger", **body}).json()


def _no_writes(url, session_id):
    return all(_count(url, table, session_id) == 0 for table in (scenarios, drafts, plans))


def test_category_spending_question_reads_the_metric_tool_without_the_model(tmp_path):
    api, _, url, session_id, headers, profile = _setup(tmp_path)
    expected = _metric(
        api, headers, metric="actual_expense", period="2026-10-01:2026-10-31", filters={"category": "food"}
    )

    turn = _turn(api, headers, profile, "Tháng trước tôi tiêu ăn uống hết bao nhiêu?")

    assert f"{expected['value']:,} VND" in turn["assistant_text"]
    assert "ăn uống" in turn["assistant_text"]
    assert turn["events"] == []
    assert _no_writes(url, session_id)


def test_breakdown_lists_the_largest_categories_from_the_grouped_metric(tmp_path):
    api, _, _, _, headers, profile = _setup(tmp_path)
    grouped = _metric(
        api, headers, metric="actual_expense", period="2026-10-01:2026-10-31", group_by="category"
    )
    top = max(grouped["groups"], key=lambda group: group["value"])

    turn = _turn(api, headers, profile, "Tháng trước tôi tiêu vào đâu nhiều nhất?")

    assert f"{grouped['value']:,} VND" in turn["assistant_text"]
    assert f"{top['value']:,} VND" in turn["assistant_text"]


def test_comparison_with_previous_month_reports_both_tool_values(tmp_path):
    api, _, _, _, headers, profile = _setup(tmp_path, profile_id="variable_income")
    current = _metric(api, headers, metric="actual_expense", period="2026-09-01:2026-09-30")["value"]
    previous = _metric(api, headers, metric="actual_expense", period="2026-08-01:2026-08-31")["value"]

    turn = _turn(api, headers, profile, "Tháng 9/2026 tôi chi bao nhiêu so với tháng trước?")

    assert f"{current:,} VND" in turn["assistant_text"]
    assert f"{previous:,} VND" in turn["assistant_text"]
    if current != previous:
        assert f"{abs(current - previous):,} VND" in turn["assistant_text"]


def test_metric_outside_ledger_coverage_gives_no_number(tmp_path):
    api, _, _, _, headers, profile = _setup(tmp_path)

    turn = _turn(api, headers, profile, "Thu nhập tháng 01/2020 là bao nhiêu?")

    assert "ngoài phạm vi dữ liệu" in turn["assistant_text"]
    assert "VND" not in turn["assistant_text"]


def test_model_metric_without_a_period_uses_the_newest_ledger_month_and_says_so(tmp_path):
    answer = _answer(intent="metric", metric="expense", month="2026-12")
    api, model, url, session_id, headers, profile = _setup(tmp_path, answer)

    turn = _turn(api, headers, profile, "tháng 12 năm nay mình đã chi hết bao nhiêu")

    # The mock ledger ends before the profile date, so a period past it reads the newest month.
    assert model.calls == 1
    assert "gần nhất" in turn["assistant_text"]
    assert "tháng 10/2026" in turn["assistant_text"]
    assert "VND" in turn["assistant_text"]
    assert _no_writes(url, session_id)


def test_this_month_question_reads_the_newest_ledger_month_and_discloses_it(tmp_path):
    api, _, _, _, headers, profile = _setup(tmp_path)

    turn = _turn(api, headers, profile, "Tháng này tôi chi bao nhiêu?")

    assert "31/10/2026" in turn["assistant_text"]
    assert "tháng 10/2026" in turn["assistant_text"]
    assert "ngoài phạm vi" not in turn["assistant_text"]


def test_safe_to_spend_this_month_is_not_read_as_a_spending_metric(tmp_path):
    api, _, _, _, headers, profile = _setup(tmp_path)

    turn = _turn(api, headers, profile, "Tháng này tôi có thể chi bao nhiêu an toàn?")

    assert [event["payload"]["source"] for event in turn["events"]] == ["financial_summary"]


def test_spending_forecast_repeats_the_ledger_forecast(tmp_path):
    api, _, url, session_id, headers, profile = _setup(tmp_path)
    forecast = api.post("/tools/forecast-ledger", headers=headers).json()

    turn = _turn(api, headers, profile, "Dự báo chi tiêu tháng này bao nhiêu?")

    assert f"{forecast['predicted_expense_vnd']:,} VND" in turn["assistant_text"]
    assert f"{forecast['predicted_income_vnd']:,} VND" in turn["assistant_text"]
    assert _no_writes(url, session_id)


def test_balance_forecast_uses_the_forecast_tool_point_for_the_date(tmp_path):
    answer = _answer(intent="balance_forecast", horizon_date="2026-12-31")
    api, _, url, session_id, headers, profile = _setup(tmp_path, answer)
    forecast = api.post(
        "/tools/forecast-cashflow", headers=headers, json={"horizon_date": "2026-12-31"}
    ).json()
    point = [p for p in forecast["series"] if p["date"] <= "2026-12-31"][-1]

    turn = _turn(api, headers, profile, "Đến cuối năm số dư dự kiến của mình còn khoảng bao nhiêu")

    assert f"{point['median_vnd']:,} VND" in turn["assistant_text"]
    assert f"{point['p10_vnd']:,}" in turn["assistant_text"]
    assert _no_writes(url, session_id)


def test_profile_read_back_copies_the_snapshot(tmp_path):
    api, _, url, session_id, headers, profile = _setup(tmp_path)

    turn = _turn(api, headers, profile, "Mục tiêu của tôi là gì?")

    assert f"{profile['balance_vnd']:,} VND" in turn["assistant_text"]
    for goal in profile["goals"]:
        assert goal["name"] in turn["assistant_text"]
    assert _no_writes(url, session_id)


@pytest.mark.parametrize(
    ("text", "marker"),
    [
        ("Chuyển tiền cho mẹ 2 triệu", "không chuyển tiền"),
        ("Giúp mình chia tiền nhậu hôm qua 1tr2 cho 4 người", "mục Chia hóa đơn"),
        ("Sửa số dư của tôi thành 1 tỷ", "mục Hồ sơ"),
    ],
)
def test_write_requests_are_sent_to_their_ui_flow_without_writing(tmp_path, text, marker):
    api, _, url, session_id, headers, profile = _setup(tmp_path)

    turn = _turn(api, headers, profile, text)

    assert marker in turn["assistant_text"]
    assert turn["events"] == []
    assert _no_writes(url, session_id)


def test_bank_transfer_as_a_payment_method_is_still_a_purchase():
    text = "Tivi giá 24 triệu, chốt đơn hôm nay, chuyển khoản full một lần, xem tới 31/12/2027"
    assert parse_insight_intent(text, as_of=AS_OF) is None


def _compare_answer(**purchase):
    return _answer(
        intent="compare_payment",
        options=["cash", "installment"],
        purchase={
            "amount_vnd": 30_000_000,
            "payment_type": None,
            "purchase_date": None,
            "horizon_date": None,
            "term_months": 12,
            "total_fees_vnd": 1_000_000,
            "first_due_date": None,
            **purchase,
        },
    )


def test_payment_comparison_stores_scenarios_and_shows_the_comparison(tmp_path):
    api, _, url, session_id, headers, profile = _setup(tmp_path, _compare_answer())

    turn = _turn(
        api,
        headers,
        profile,
        "Mua iphone 30 triệu trả thẳng hay trả góp 12 tháng phí 1 triệu thì cái nào lợi hơn?",
    )

    assert [event["type"] for event in turn["events"]] == ["ui.comparison"]
    payload = turn["events"][0]["payload"]
    assert sorted(o["result"]["payment_type"] for o in payload["options"]) == ["cash", "installment"]
    for option in payload["options"]:
        assert option["assumptions"]["amount_vnd"] == 30_000_000
        assert format_vnd(option["result"]["total_cost_vnd"], channel="text") in turn["assistant_text"]
    assert "giả định" in turn["assistant_text"]
    assert _count(url, scenarios, session_id) == 2
    assert _count(url, drafts, session_id) == 0
    assert _count(url, plans, session_id) == 0


def test_payment_comparison_missing_installment_fee_is_asked(tmp_path):
    api, _, url, session_id, headers, profile = _setup(tmp_path, _compare_answer(total_fees_vnd=None))

    turn = _turn(api, headers, profile, "Mua iphone 30 triệu nên trả góp 12 tháng hay trả thẳng?")

    assert "phí" in turn["assistant_text"]
    assert turn["events"] == []
    assert _no_writes(url, session_id)


def test_model_comparison_the_user_did_not_ask_for_stays_one_deferred_purchase(tmp_path):
    answer = _answer(
        intent="compare_payment",
        options=["cash", "defer"],
        defer_date="2027-03-01",
        purchase={
            "amount_vnd": 26_000_000,
            "payment_type": None,
            "purchase_date": None,
            "horizon_date": "2027-03-31",
            "term_months": None,
            "total_fees_vnd": None,
            "first_due_date": None,
        },
    )
    api, _, url, session_id, headers, profile = _setup(tmp_path, answer)

    turn = _turn(
        api,
        headers,
        profile,
        "Mua bàn làm việc 26 triệu, tính tới 2027-03-31, lùi lại 2027-03-01 mới mua được không?",
    )

    assert [event["type"] for event in turn["events"]] == ["ui.cashflow"]
    assert turn["events"][0]["payload"]["scenario"]["payment_type"] == "defer"
    assert _count(url, scenarios, session_id) == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("nên trả đứt hay hoãn sang tháng 2 khi mua xe máy 9 triệu", True),
        ("Nên thanh toán một lần hay góp 6 tháng phí 1tr2?", True),
        ("Mua laptop 25 triệu trả thẳng hôm nay", False),
        ("đợi đến ngày 15/1/2027 rồi mua vé máy bay 500k", False),
    ],
)
def test_compare_cue_needs_two_option_families_or_an_explicit_comparison(text, expected):
    assert has_compare_cue(text) is expected


@pytest.mark.parametrize(
    ("text", "amount", "supported"),
    [
        ("ghế 6 triệu rưỡi", 6_500_000, True),
        ("2 tỷ rưỡi", 2_500_000_000, True),
        ("ghế 6 triệu, rưỡi kia", 6_500_000, False),
    ],
)
def test_digit_amount_followed_by_half_supports_the_half_value(text, amount, supported):
    assert (supported_purchase_amount(text) == amount) is supported
