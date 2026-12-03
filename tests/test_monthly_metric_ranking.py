"""A question about the largest month must retain dimension, coverage and ties."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from fintwin.agent.insights import metric_answer_text, parse_insight_intent
from fintwin.agent.llm_nlu import LlmIntentInterpreter, LlmUnderstanding, to_interpretation
from fintwin.agent.text_router import MetricArguments
from fintwin.app import create_app
from fintwin.db_schema import drafts, plans, scenarios
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select

QUESTION = "trong năm nay tháng nào tôi chi nhiều nhất"
AS_OF = date(2026, 11, 28)


class Model:
    def __init__(self, **fields):
        self.fields = fields

    def complete_json(self, **kwargs):
        return {"intent": "metric", "metric": "expense", "month": "2026-01", "month_to": "2026-10", **self.fields}


def setup(tmp_path, model=None):
    url = f"sqlite+pysqlite:///{tmp_path / 'ranking.db'}"
    interpreter = LlmIntentInterpreter(model) if model else None
    api = TestClient(create_app(url, intent_interpreter=interpreter, conversation_client=None))
    session = api.post("/demo/session", json={"profile_id": "standard"}).json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    profile = api.get("/profile", headers=headers).json()
    chat = api.post("/conversations", headers=headers, json={}).json()["id"]
    return api, headers, profile, chat, url


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("model", [None, Model(breakdown=True), Model(group_by="month", ranking="max", breakdown=True)])
def test_reported_question_ranks_months_with_all_ties_and_no_writes(tmp_path, saved, model):
    api, headers, profile, chat, url = setup(tmp_path, model)
    route = f"/conversations/{chat}/turns" if saved else "/agent/turns"
    response = api.post(route, headers=headers, json={"input_text": QUESTION, "snapshot_id": profile["snapshot_id"]})
    assert response.status_code == 200, response.text
    text = response.json()["assistant_text"]
    assert "bằng nhau" in text and "18,000,000 VND mỗi tháng" in text
    for month in range(1, 11):
        assert f"{month:02}/2026" in text
    assert "phần còn lại" in text and "chưa có đủ dữ liệu" in text
    assert "nhà ở" not in text and "giải trí" not in text
    assert response.json()["events"] == []
    assert api.get("/profile", headers=headers).json() == profile
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            for table in (drafts, plans, scenarios):
                assert connection.scalar(select(func.count()).select_from(table)) == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize(("question", "ranking", "category"), [
    (QUESTION, "max", None),
    ("Năm 2026 tháng nào chi ít nhất?", "min", None),
    ("Tháng nào tôi chi ăn uống nhiều nhất năm nay?", "max", "food"),
    ("Thu nhập theo từng tháng năm nay thế nào?", None, None),
])
def test_rule_fallback_preserves_dimension(question, ranking, category):
    intent = parse_insight_intent(question, as_of=AS_OF)
    assert intent is not None and intent.metric is not None
    assert intent.metric.group_by == "month"
    assert (intent.metric.ranking, intent.metric.category) == (ranking, category)


@pytest.mark.parametrize(("ranking", "groups", "expected", "excluded"), [
    ("max", [("2026-01", 30), ("2026-02", 70), ("2026-03", 50)], "02/2026", "03/2026 có"),
    ("max", [("2026-01", 70), ("2026-02", 70), ("2026-03", 50)], "01/2026, 02/2026", "03/2026 có"),
    ("min", [("2026-01", 0), ("2026-02", 70), ("2026-03", 50)], "01/2026", "02/2026 có"),
])
def test_server_ranks_values_and_preserves_ties_and_zero_months(ranking, groups, expected, excluded):
    args = MetricArguments("actual_expense", date(2026, 1, 1), date(2026, 3, 31), group_by="month", ranking=ranking)
    text = metric_answer_text(args, sum(value for _, value in groups), groups=groups)
    assert expected in text and excluded not in text
    assert "Nhiều nhất là:" not in text


@pytest.mark.parametrize(("question", "expected"), [
    ("Tháng nào tôi chi nhiều nhất?", "năm nào hoặc khoảng tháng nào"),
    ("Năm 2027 tháng nào tôi chi nhiều nhất?", "chưa có số liệu cho kỳ này"),
    ("Năm 2024 tháng nào tôi chi nhiều nhất?", "chưa có số liệu cho kỳ này"),
])
def test_missing_or_uncovered_period_cannot_fall_back_to_one_other_month(tmp_path, question, expected):
    api, headers, profile, _, _ = setup(tmp_path)
    response = api.post("/agent/turns", headers=headers, json={"input_text": question, "snapshot_id": profile["snapshot_id"]})
    assert response.status_code == 200
    assert expected in response.json()["assistant_text"]
    assert "VND" not in response.json()["assistant_text"]


def test_llm_month_dimension_wins_over_old_breakdown_flag():
    result = to_interpretation(LlmUnderstanding(
        intent="metric", metric="expense", month="2026-01", month_to="2026-10",
        group_by="month", ranking="max", breakdown=True, compare_previous=True, category="food",
    ), as_of=AS_OF)
    args = result.intent.metric
    assert args.group_by == "month" and args.ranking == "max" and args.category == "food"
    assert not args.breakdown and not args.compare_previous
    with pytest.raises(ValidationError):
        LlmUnderstanding(intent="metric", group_by="arbitrary_sql")
