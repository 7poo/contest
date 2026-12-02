"""Goal advice: funding arithmetic fixtures, and whole-story scenarios that combine the
profile, the ledger's latest month, the ledger forecast and the profile context.

The arithmetic is checked against hand-computed integers. The scenarios check the plumbing: the
agent's review must be built from the same server figures the tools return, must change when the
context changes, and must never write or invent a goal.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from fintwin.advice import GoalAdviceInput, goal_funding_brief
from fintwin.agent.insights import parse_goal_advice
from fintwin.agent.vi_format import format_vnd
from fintwin.app import create_app
from fintwin.db_schema import drafts, plans, profile_context_drafts, scenarios
from sqlalchemy import create_engine, func, select

QUESTION = (
    "nếu mà tôi đặt mục tiêu như là mua một chiếc xe honda aver giá trị giá sáu mươi triệu "
    "thì làm sao để cho cái dòng tiền tài chính của tôi thực sự nó mạnh"
)


def _input(**changes):
    base = {
        "goal_vnd": 60_000_000,
        "target_months": None,
        "balance_vnd": 35_000_000,
        "reserve_vnd": 15_000_000,
        "income_basis_vnd": 20_000_000,
        "expense_basis_vnd": 18_000_000,
        "unrecorded_debt_payment_vnd": 0,
        "reserve_gap_vnd": 39_000_000,
        "forecast_net_vnd": 2_000_000,
        "category_spend_vnd": {"lifestyle": 4_500_000, "food": 3_500_000},
    }
    base.update(changes)
    return GoalAdviceInput(**base)


def test_funding_brief_matches_hand_computed_integers():
    brief = goal_funding_brief(_input(target_months=12))

    assert brief["monthly_capacity_vnd"] == 2_000_000
    assert brief["free_cash_vnd"] == 20_000_000  # balance above the reserve floor
    assert brief["need_more_vnd"] == 40_000_000
    assert brief["months_at_capacity"] == 20
    assert brief["target_months"] == 12
    assert brief["required_per_month_vnd"] == 3_333_334  # ceil(40M / 12)
    assert brief["gap_per_month_vnd"] == 1_333_334
    assert brief["target_feasible"] is False
    assert brief["reserve_and_goal_vnd"] == 79_000_000  # 39M gap + 60M goal - 20M free cash
    assert brief["months_reserve_and_goal"] == 40
    assert brief["discretionary"] == {"lifestyle": 4_500_000}  # food is not discretionary
    assert brief["trim_per_month_vnd"] == 2_250_000
    assert brief["capacity_with_trim_vnd"] == 4_250_000
    assert brief["months_with_trim"] == 10  # ceil(40M / 4.25M) = 10
    assert brief["trim_closes_gap"] is True


def test_capacity_is_the_lower_of_the_average_surplus_and_the_forecast_net():
    assert goal_funding_brief(_input(forecast_net_vnd=1_000_000))["monthly_capacity_vnd"] == 1_000_000
    assert goal_funding_brief(_input(forecast_net_vnd=9_000_000))["monthly_capacity_vnd"] == 2_000_000
    assert goal_funding_brief(_input(forecast_net_vnd=None))["monthly_capacity_vnd"] == 2_000_000


def test_a_debt_payment_missing_from_the_ledger_reduces_the_surplus_once():
    brief = goal_funding_brief(_input(unrecorded_debt_payment_vnd=500_000, forecast_net_vnd=None))

    assert brief["surplus_basis_vnd"] == 1_500_000
    assert brief["months_at_capacity"] == 27  # ceil(40M / 1.5M)


def test_no_surplus_means_no_timeline_and_the_trim_is_the_only_capacity():
    brief = goal_funding_brief(_input(expense_basis_vnd=21_000_000, forecast_net_vnd=None))

    assert brief["surplus_basis_vnd"] == -1_000_000
    assert brief["months_at_capacity"] is None
    assert brief["months_reserve_and_goal"] is None
    # The trim first covers the 1M deficit: 2.25M - 1M = 1.25M, so ceil(40M / 1.25M) = 32 months.
    assert brief["capacity_with_trim_vnd"] == 1_250_000
    assert brief["months_with_trim"] == 32


def test_a_trim_smaller_than_the_deficit_gives_no_timeline():
    brief = goal_funding_brief(
        _input(income_basis_vnd=15_000_000, forecast_net_vnd=None, target_months=12)
    )  # surplus is -3M, the trim is 2.25M

    assert brief["monthly_capacity_vnd"] == -3_000_000
    assert brief["capacity_with_trim_vnd"] == 0
    assert brief["months_with_trim"] is None
    assert brief["trim_closes_gap"] is False


def test_a_trim_equal_to_the_deficit_still_gives_no_timeline():
    brief = goal_funding_brief(_input(expense_basis_vnd=22_250_000, forecast_net_vnd=None))

    assert brief["monthly_capacity_vnd"] == -2_250_000
    assert brief["capacity_with_trim_vnd"] == 0
    assert brief["months_with_trim"] is None


def test_a_missing_term_means_no_required_amount_and_no_feasibility_verdict():
    brief = goal_funding_brief(_input())

    assert brief["target_months"] is None
    assert brief["required_per_month_vnd"] is None
    assert brief["gap_per_month_vnd"] is None
    assert brief["target_feasible"] is None
    assert brief["trim_closes_gap"] is None
    assert brief["months_at_capacity"] == 20  # the timeline does not need a term


def test_an_unrecorded_debt_payment_is_deducted_from_the_forecast_as_well_as_the_average():
    # Average surplus 2M - 0.5M = 1.5M; forecast 1.2M - 0.5M = 0.7M. The lower one is the capacity.
    brief = goal_funding_brief(_input(unrecorded_debt_payment_vnd=500_000, forecast_net_vnd=1_200_000))

    assert brief["surplus_basis_vnd"] == 1_500_000
    assert brief["forecast_net_vnd"] == 700_000
    assert brief["monthly_capacity_vnd"] == 700_000
    assert brief["months_at_capacity"] == 58  # ceil(40M / 0.7M)


def test_cash_above_the_reserve_floor_can_cover_the_goal_outright():
    brief = goal_funding_brief(_input(balance_vnd=100_000_000, reserve_vnd=15_000_000, target_months=12))

    assert brief["need_more_vnd"] == 0
    assert brief["months_at_capacity"] == 0
    assert brief["months_with_trim"] == 0
    assert brief["target_feasible"] is True


def test_a_reserve_below_the_floor_never_counts_as_free_cash():
    brief = goal_funding_brief(_input(balance_vnd=10_000_000, reserve_vnd=15_000_000))

    assert brief["free_cash_vnd"] == 0
    assert brief["need_more_vnd"] == 60_000_000


@pytest.mark.parametrize("capacity", [1, 999_999, 2_000_000, 3_333_333, 60_000_000])
def test_a_timeline_is_the_smallest_whole_number_of_months_that_covers_the_need(capacity):
    brief = goal_funding_brief(
        _input(
            income_basis_vnd=18_000_000 + capacity,
            forecast_net_vnd=None,
            category_spend_vnd=None,
            target_months=12,
        )
    )
    months, need = brief["months_at_capacity"], brief["need_more_vnd"]

    assert months * capacity >= need > (months - 1) * capacity
    assert all(isinstance(brief[key], int) for key in ("need_more_vnd", "required_per_month_vnd"))


@pytest.mark.parametrize("changes", [{"goal_vnd": 0}, {"goal_vnd": -5}, {"target_months": 0}, {"target_months": 121}])
def test_invalid_goals_are_rejected(changes):
    with pytest.raises(ValueError):
        goal_funding_brief(_input(**changes))


@pytest.mark.parametrize(
    ("text", "amount", "months"),
    [
        (QUESTION, 60_000_000, None),
        ("mua xe 60 triệu thì dòng tiền của tôi có chịu nổi không", 60_000_000, None),
        ("tôi muốn tiết kiệm 60 triệu mua xe trong 12 tháng thì mỗi tháng cần bao nhiêu", 60_000_000, 12),
        ("làm sao để mua laptop 25 triệu mà dòng tiền vẫn an toàn", 25_000_000, None),
    ],
)
def test_goal_advice_questions_are_recognized(text, amount, months):
    parsed = parse_goal_advice(text)

    assert parsed is not None
    assert (parsed.amount_vnd, parsed.target_months) == (amount, months)


@pytest.mark.parametrize(
    "text",
    [
        "mua laptop 20 triệu trả góp 6 tháng thì làm sao",
        "so sánh trả thẳng và trả góp cho cái xe 60 triệu",
        "tháng này tôi chi bao nhiêu",
        "làm sao để tiết kiệm nhiều hơn",
        "mua xe giá khoảng 60 đến 70 triệu thì làm sao",
        "Lập kế hoạch cho quỹ khẩn cấp",
        "sửa lại số dư của tôi thành 60 triệu để mua xe thì làm sao",
        "mục tiêu mua xe 60 triệu, làm sao để lưu vào hồ sơ",
        "tư vấn rồi lưu giúp tôi mục tiêu mua xe 60 triệu, làm sao để dòng tiền mạnh",
        "tạo mục tiêu mua xe 60 triệu giúp tôi, làm sao cho nhanh",
        "đồng ý, mua xe 60 triệu thì làm sao",
    ],
)
def test_requests_that_are_not_goal_advice_are_left_to_other_flows(text):
    assert parse_goal_advice(text) is None


@pytest.mark.parametrize(("months", "rejected"), [(0, 0), (121, 121), (999, 999)])
def test_a_term_outside_the_allowed_range_is_kept_as_rejected_never_defaulted(months, rejected):
    parsed = parse_goal_advice(f"mua xe 60 triệu trong {months} tháng thì làm sao để dòng tiền mạnh")

    assert parsed is not None
    assert parsed.target_months is None
    assert parsed.rejected_target_months == rejected


@pytest.fixture
def env(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'goal-advice.db'}"
    api = TestClient(create_app(url))

    def open_session(profile_id):
        created = api.post("/demo/session", json={"profile_id": profile_id}).json()
        headers = {"Authorization": f"Bearer {created['token']}"}
        return created["session_id"], headers, api.get("/profile", headers=headers).json()

    return api, url, open_session


def _ask(api, headers, profile, text):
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
                for table in (drafts, plans, scenarios, profile_context_drafts)
            )
    finally:
        engine.dispose()


def _server_figures(api, headers, profile):
    """The numbers the review must be built from, read through the public tools."""
    assessment = api.get("/profile/context", headers=headers).json()["assessment"]
    forecast = api.post("/tools/forecast-ledger", headers=headers).json()
    spend = api.post(
        "/tools/semantic-query",
        headers=headers,
        json={
            "snapshot_id": profile["snapshot_id"],
            "query": {
                "operation": "metric",
                "metric": "actual_expense",
                "start_date": "2026-10-01",
                "end_date": "2026-10-31",
                "group_by": "category",
            },
        },
    ).json()
    categories = {group["key"]: int(group["value"]) for group in spend["groups"]}
    return assessment, forecast, categories


@pytest.mark.parametrize("profile_id", ["standard", "steady_salary", "variable_income", "tight_budget"])
def test_the_review_is_built_from_the_same_figures_the_tools_return(env, profile_id):
    api, url, open_session = env
    session_id, headers, profile = open_session(profile_id)
    assessment, forecast, categories = _server_figures(api, headers, profile)
    debts = api.get("/profile/context", headers=headers).json()["debts"]
    unrecorded = sum(item["monthly_payment_vnd"] for item in debts if item["recorded_in_ledger_category"] is None)
    expected = goal_funding_brief(
        GoalAdviceInput(
            goal_vnd=60_000_000,
            target_months=None,
            balance_vnd=profile["balance_vnd"],
            reserve_vnd=profile["reserve_vnd"],
            income_basis_vnd=assessment["monthly_income_basis_vnd"],
            expense_basis_vnd=assessment["monthly_expense_basis_vnd"],
            unrecorded_debt_payment_vnd=unrecorded,
            reserve_gap_vnd=assessment["reserve_gap_vnd"],
            forecast_net_vnd=forecast["predicted_net_vnd"],
            category_spend_vnd=categories,
        )
    )

    text = _ask(api, headers, profile, QUESTION)["assistant_text"]

    assert text.startswith("Kết luận:")
    assert _vnd(expected["need_more_vnd"]) in text
    assert _vnd(assessment["monthly_income_basis_vnd"]) in text
    assert _vnd(assessment["monthly_expense_basis_vnd"]) in text
    assert _vnd(abs(expected["forecast_net_vnd"])) in text  # the forecast, after the unrecorded payment
    # No term was stated, so no required monthly amount is invented; the answer asks for it once.
    assert "Bạn muốn hoàn thành trong bao lâu" in text
    assert "Muốn xong trong" not in text
    assert f"khoảng {expected['months_at_capacity']} tháng" in text or (
        expected["months_at_capacity"] >= 24 and f"{expected['months_at_capacity']} tháng (khoảng" in text
    )
    assert "mô phỏng" in text
    assert "Bạn muốn ưu tiên mục tiêu nào" not in text and "là số dư" not in text
    assert _writes(url, session_id) == 0


def test_a_spoken_amount_with_a_balance_sounding_phrase_is_not_read_as_a_balance(env):
    api, url, open_session = env
    session_id, headers, profile = open_session("standard")

    text = _ask(api, headers, profile, "mua xe 60 triệu thì dòng tiền của tôi có chịu nổi không")["assistant_text"]

    assert text.startswith("Kết luận:") and "là số dư" not in text
    assert _writes(url, session_id) == 0


def test_the_review_follows_a_context_edit_that_adds_a_payment_the_ledger_does_not_record(env):
    api, _, open_session = env
    _, headers, profile = open_session("standard")
    before = _ask(api, headers, profile, QUESTION)["assistant_text"]
    assert "dư khoảng 2.000.000 đồng/tháng" in before
    debt = {
        "kind": "personal_loan",
        "label": "Vay mua điện thoại",
        "balance_vnd": 30_000_000,
        "monthly_payment_vnd": 2_000_000,
        "annual_rate_bp": 1_800,
        "remaining_months": 15,
        "next_due_date": "2026-12-15",
        "recorded_in_ledger_category": None,
    }
    drafted = api.post(
        "/profile/context/drafts",
        headers=headers,
        json={"base_snapshot_id": profile["snapshot_id"], "base_version": profile["version"], "debts": [debt]},
    ).json()
    confirmed = api.post(
        f"/profile/context/drafts/{drafted['draft_id']}/confirm",
        headers={**headers, "Idempotency-Key": "advice-debt"},
    )
    assert confirmed.status_code == 200
    fresh = api.get("/profile", headers=headers).json()

    after = _ask(api, headers, fresh, QUESTION)["assistant_text"]

    assert "không dư" in after
    assert "chưa để dành được đồng nào" in after
    assert "lãi suất cao" in after  # the new 18% loan is flagged beside the goal


def test_a_whole_conversation_stays_consistent_and_writes_nothing(env):
    api, url, open_session = env
    session_id, headers, profile = open_session("standard")
    conversation = api.post("/conversations", json={}, headers=headers).json()["id"]

    def say(text):
        response = api.post(
            f"/conversations/{conversation}/turns",
            headers=headers,
            json={"input_text": text, "snapshot_id": profile["snapshot_id"]},
        )
        assert response.status_code == 200, response.text
        return response.json()["assistant_text"]

    health = say("hiện tại hồ sơ tài chính của tôi có an toàn không nhờ")
    last_month = say("tháng trước tôi chi tiêu những gì nhiều nhất")
    advice = say(QUESTION)

    assessment = api.get("/profile/context", headers=headers).json()["assessment"]
    gap = _vnd(assessment["reserve_gap_vnd"])
    assert gap in health and gap in advice  # the same reserve gap in both answers
    assert "tháng 10/2026" in last_month
    assert advice.startswith("Kết luận:")
    assert _writes(url, session_id) == 0
    assert date.fromisoformat(profile["as_of"]) == date(2026, 11, 28)
