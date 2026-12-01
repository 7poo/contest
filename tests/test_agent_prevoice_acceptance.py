"""Acceptance cases for the Vietnamese assistant before connecting live audio."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import fintwin.app as app_module
import pytest
from fastapi.testclient import TestClient
from fintwin.db_schema import drafts, scenarios
from fintwin.semantic.query import SemanticQuery
from sqlalchemy import create_engine, func, select

_PURCHASE = (
    "Tạo bản nháp kế hoạch mua máy tính 10 triệu trả thẳng "
    "vào ngày 2026-11-28, tính đến ngày 2026-12-28."
)
_OCTOBER = {"start_date": "2026-10-01", "end_date": "2026-10-31"}


@pytest.fixture
def demo(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'prevoice.sqlite'}"
    with TestClient(app_module.create_app(url, intent_interpreter=None)) as api:
        yield api, url


def _open(api, profile_id):
    response = api.post("/demo/session", json={"profile_id": profile_id})
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    profile = api.get("/profile", headers=headers).json()
    return headers, profile


def _body(profile, text, cursor=None):
    body = {"input_text": text, "snapshot_id": profile["snapshot_id"], "request_id": str(uuid4())}
    if cursor is not None:
        body.update(workflow_id=cursor["workflow_id"], workflow_revision=cursor["workflow_revision"])
    return body


def _turn(api, headers, profile, text, cursor=None):
    response = api.post("/agent/turns", headers=headers, json=_body(profile, text, cursor))
    assert response.status_code == 200, response.text
    return response.json()


def _event(turn, kind):
    event, = [event for event in turn["events"] if event["type"] == kind]
    for key in ("session_id", "turn_id", "snapshot_id"):
        assert event[key] == turn[key]
    return event["payload"]


def _count(url, table):
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return connection.scalar(select(func.count()).select_from(table))
    finally:
        engine.dispose()


def _replace_profile(api, headers, profile, **changes):
    body = {key: profile[key] for key in ("as_of", "balance_vnd", "reserve_vnd", "items", "goals")}
    body.update(base_snapshot_id=profile["snapshot_id"], base_version=profile["version"], **changes)
    draft = api.post("/profile/drafts", headers=headers, json=body)
    assert draft.status_code == 200, draft.text
    receipt = api.post(
        f"/profile/drafts/{draft.json()['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": str(uuid4())},
    )
    assert receipt.status_code == 200, receipt.text
    return api.get("/profile", headers=headers).json()


def test_before_payday_summary_uses_scheduled_salary_and_excludes_payday(demo):
    api, _ = demo
    headers, profile = _open(api, "standard")
    turn = _turn(api, headers, profile, "Tôi có thể chi bao nhiêu trước kỳ lương?")

    payload = _event(turn, "ui.cashflow")
    assert payload["horizon_date"] == "2026-11-30"
    assert payload["summary"]["available_vnd"] == 12_000_000
    assert payload["summary"]["minimum_balance_vnd"] == 27_000_000
    assert "30/11/2026" in turn["assistant_text"]
    assert "12.000.000 đồng" in turn["assistant_text"]


def test_before_payday_summary_asks_for_date_when_salary_is_not_scheduled(demo):
    api, _ = demo
    headers, profile = _open(api, "variable_income")
    turn = _turn(api, headers, profile, "Tôi có thể chi bao nhiêu trước kỳ lương?")

    assert turn["events"] == []
    assert "đến ngày nào" in turn["assistant_text"]
    assert "đồng" not in turn["assistant_text"]


def test_ledger_reads_during_planning_use_the_same_numbers_and_keep_revision(demo, monkeypatch):
    api, _ = demo
    headers, profile = _open(api, "standard")
    start = _turn(api, headers, profile, "Lập kế hoạch tài chính của tôi")
    plans = {
        "Tháng 10/2026 có bao nhiêu giao dịch?": {"operation": "count"},
        "Tổng chi tiêu thực tế tháng 10/2026 là bao nhiêu?": {
            "operation": "metric", "metric": "actual_expense",
        },
    }
    calls = []

    def planner(question, *, as_of):
        calls.append(question)
        return SemanticQuery.model_validate(plans[question] | _OCTOBER)

    monkeypatch.setattr(app_module, "plan_semantic_question", planner)
    count_question, metric_question = plans
    count = _turn(api, headers, profile, f"Tra cuu {count_question}", start)
    assert "122 giao dịch" in count["assistant_text"]
    semantic = _turn(api, headers, profile, f"Tra cứu: {metric_question}", start)
    natural = _turn(api, headers, profile, metric_question, start)
    assert calls == [count_question, metric_question]
    for turn in (semantic, natural):
        assert "18000000" in turn["assistant_text"].replace(",", "").replace(".", "")
        assert turn["workflow_id"] is None
    query = api.post(
        "/tools/semantic-query",
        headers=headers,
        json={"snapshot_id": profile["snapshot_id"], "query": plans[metric_question] | _OCTOBER},
    )
    assert query.status_code == 200, query.text
    assert query.json()["value"] == 18_000_000
    assert query.json()["metric_version"] == "v2"
    assert query.json()["history_scope"] == "seed_only"
    result = _turn(
        api, headers, profile, "Ưu tiên mục tiêu demo emergency top-up, đến ngày 2027-11-28", start
    )
    assert result["workflow_revision"] == start["workflow_revision"] + 1
    assert result["workflow"]["status"] == "comparison_ready"
    stale_read = api.post(
        "/agent/turns", headers=headers, json=_body(profile, f"Tra cứu: {count_question}", start)
    )
    assert stale_read.status_code == 409
    assert calls == [count_question, metric_question]


def test_natural_transaction_count_preserves_filter_and_planning_cursor(demo, monkeypatch):
    api, url = demo
    headers, profile = _open(api, "standard")
    start = _turn(api, headers, profile, "Lập kế hoạch tài chính của tôi")

    def unexpected_planner(*args, **kwargs):
        pytest.fail("Natural transaction count called the semantic model")

    monkeypatch.setattr(app_module, "semantic_planner_configured", lambda: True)
    monkeypatch.setattr(app_module, "plan_semantic_question", unexpected_planner)
    response = api.post(
        "/tools/semantic-query",
        headers=headers,
        json={
            "snapshot_id": profile["snapshot_id"],
            "query": {"operation": "count", "category": "food"} | _OCTOBER,
        },
    )
    assert response.status_code == 200, response.text
    scoped_count = response.json()["count"]
    assert scoped_count == 46
    before = (_count(url, drafts), _count(url, scenarios))

    categorized = _turn(api, headers, profile, "Tháng 10/2026 có bao nhiêu giao dịch ăn uống?", start)
    all_rows = _turn(api, headers, profile, "Có bao nhiêu giao dịch tháng 10/2026?", start)
    ambiguous = _turn(
        api, headers, profile, "Tháng 10/2026 có bao nhiêu giao dịch ăn uống và mua sắm?", start
    )
    assert f"Có {scoped_count} giao dịch" in categorized["assistant_text"]
    assert "danh mục ăn uống" in categorized["assistant_text"]
    assert "Có 122 giao dịch" in all_rows["assistant_text"]
    assert "Bạn muốn đếm giao dịch" in ambiguous["assistant_text"]
    for turn in (categorized, all_rows, ambiguous):
        assert turn["workflow_id"] is None
        assert turn["workflow_revision"] is None
        assert turn["events"] == []
    assert (_count(url, drafts), _count(url, scenarios)) == before

    continued = _turn(
        api, headers, profile, "Ưu tiên mục tiêu demo emergency top-up, đến ngày 2027-11-28", start
    )
    assert continued["workflow_revision"] == start["workflow_revision"] + 1


def test_binh_natural_planning_explain_repeat_draft_and_confirm(demo):
    api, url = demo
    headers, profile = _open(api, "steady_salary")
    start = _turn(api, headers, profile, "Lập kế hoạch cho quỹ khẩn cấp và chuyến du lịch của mình.")
    assert start["workflow"]["status"] == "collecting"
    chosen = _turn(api, headers, profile, "Ưu tiên quỹ khẩn cấp trước.", start)
    if chosen["workflow"]["status"] == "collecting":
        chosen = _turn(api, headers, profile, "Đúng rồi.", chosen)
    first = _event(chosen, "ui.comparison")

    changed = _turn(api, headers, profile, "Khoan, nếu ưu tiên du lịch thì sao?", chosen)
    second = _event(changed, "ui.comparison")
    assert second["horizon_date"] == first["horizon_date"] == "2027-10-01"
    assert changed["workflow_revision"] > chosen["workflow_revision"]
    assert {row["delta_vnd"] for row in second["allocation_deltas"]} == {0}
    for option in second["options"]:
        output = option["planning_output"]
        assert {goal["funded_at_deadline_vnd"] for goal in output["goals"]} == {50_000_000, 20_000_000}
        assert output["planned"]["after_allocation"]["minimum_balance_vnd"] == 80_000_000
        assert output["stress"]["after_allocation"]["minimum_balance_vnd"] == 59_800_000
        assert output["draft_eligible"]
    assert [event["type"] for event in changed["events"]] == ["ui.comparison"]
    assert _count(url, drafts) == 0

    ambiguous = _turn(api, headers, profile, "Số đó tính thế nào?", changed)
    assert ambiguous["workflow_revision"] == changed["workflow_revision"]
    assert "phân bổ" in ambiguous["assistant_text"].casefold()
    assert "dự phòng" in ambiguous["assistant_text"].casefold()
    explained = _turn(api, headers, profile, "Dự phòng.", ambiguous)
    assert explained["workflow_revision"] == changed["workflow_revision"]
    for amount in ("80.000.000", "59.800.000", "30.000.000"):
        assert amount in explained["assistant_text"]
    repeated = _turn(api, headers, profile, "Nhắc lại.", explained)
    assert repeated["workflow_revision"] == changed["workflow_revision"]
    assert repeated["assistant_text"] == changed["assistant_text"]
    stale = api.post("/agent/turns", headers=headers, json=_body(profile, "Tạo bản nháp phương án 1", chosen))
    assert stale.status_code == 409

    body = _body(profile, "Lấy phương án ưu tiên du lịch, tạo nháp giúp mình.", changed)
    drafted = api.post("/agent/turns", headers=headers, json=body)
    assert drafted.status_code == 200, drafted.text
    draft = _event(drafted.json(), "ui.draft")
    retry = api.post("/agent/turns", headers=headers, json=body)
    assert retry.json() == drafted.json()
    assert _count(url, drafts) == 1
    assert api.get("/plans", headers=headers).json()["plans"] == []
    spoken = _turn(api, headers, profile, "Đồng ý, lưu luôn.", drafted.json())
    assert spoken["workflow"]["status"] == "awaiting_confirmation"
    stopped = _turn(api, headers, profile, "Dừng ở đây.", spoken)
    assert stopped["workflow"]["status"] == "awaiting_confirmation"
    assert "dừng" in stopped["assistant_text"].casefold()
    assert api.get("/plans", headers=headers).json()["plans"] == []

    confirm_url = f"/plans/{draft['draft_id']}/confirm"
    confirm_headers = headers | {"Idempotency-Key": str(uuid4())}
    receipt = api.post(confirm_url, headers=confirm_headers)
    assert receipt.status_code == 200, receipt.text
    assert api.post(confirm_url, headers=confirm_headers).json() == receipt.json()
    assert api.post("/agent/turns", headers=headers, json=body).status_code == 409
    with TestClient(app_module.create_app(url, intent_interpreter=None)) as reloaded:
        assert [plan["draft_id"] for plan in reloaded.get("/plans", headers=headers).json()["plans"]] == [
            draft["draft_id"]
        ]


def test_planning_choice_uses_ordinal_in_current_revision_and_does_not_save(demo):
    api, url = demo
    headers, profile = _open(api, "steady_salary")
    compared = _turn(api, headers, profile, "Lập kế hoạch tài chính, ưu tiên Annual travel đến ngày 2027-10-01")
    first_id = _event(compared, "ui.comparison")["options"][0]["scenario_id"]
    unclear = _turn(api, headers, profile, "Tôi chọn phương án đó", compared)
    assert "phương án 1 hay phương án 2" in unclear["assistant_text"]
    repeated = _turn(api, headers, profile, "So sánh hai phương án đó", unclear)
    assert repeated["assistant_text"] == compared["assistant_text"]
    detail = _turn(api, headers, profile, "Còn phương án đầu tiên?", repeated)
    assert "Phương án 1" in detail["assistant_text"]
    assert detail["workflow_revision"] == compared["workflow_revision"]
    assert _count(url, drafts) == 0

    chosen = _turn(api, headers, profile, "Tôi chọn phương án đó", detail)
    draft = _event(chosen, "ui.draft")
    assert draft["preview"]["scenario_id"] == first_id
    assert _count(url, drafts) == 1
    assert api.get("/plans", headers=headers).json()["plans"] == []


def test_binh_limited_budget_changes_allocation_without_breaking_reserve(demo):
    api, _ = demo
    headers, profile = _open(api, "steady_salary")
    goals = [
        goal | {"priority": 1 if goal["name"] == "Emergency fund" else 5}
        for goal in profile["goals"]
    ]
    current = _replace_profile(api, headers, profile, balance_vnd=70_000_000, items=[], goals=goals)
    compared = _turn(
        api, headers, current, "Lập kế hoạch tài chính, ưu tiên Annual travel đến ngày 2027-10-01"
    )
    result = _event(compared, "ui.comparison")
    goal_ids = {goal["name"]: goal["id"] for goal in current["goals"]}
    deltas = {goal["goal_id"]: goal["delta_vnd"] for goal in result["allocation_deltas"]}
    assert deltas[goal_ids["Annual travel"]] > 0
    assert deltas[goal_ids["Emergency fund"]] < 0
    for option in result["options"]:
        output = option["planning_output"]
        assert output["draft_eligible"]
        for path in ("planned", "stress"):
            after = output[path]["after_allocation"]
            assert after["minimum_balance_vnd"] >= current["reserve_vnd"]
            assert after["reserve_shortfall_vnd"] == 0


def test_stress_breach_blocks_draft_even_when_planned_cashflow_clears_reserve(demo):
    api, url = demo
    headers, profile = _open(api, "steady_salary")
    current = _replace_profile(api, headers, profile, balance_vnd=45_000_000, items=[])
    compared = _turn(
        api, headers, current, "Lập kế hoạch tài chính, ưu tiên Annual travel đến ngày 2027-10-01"
    )
    result = _event(compared, "ui.comparison")
    for option in result["options"]:
        output = option["planning_output"]
        assert output["planned"]["after_allocation"]["reserve_shortfall_vnd"] == 0
        assert output["stress"]["after_allocation"]["reserve_shortfall_vnd"] >= 5_200_000
        assert not output["draft_eligible"]
    rejected = _turn(api, headers, current, "Tạo bản nháp phương án 1", compared)
    assert not any(event["type"] == "ui.draft" for event in rejected["events"])
    assert _count(url, drafts) == 1  # Only the profile edit used to prepare the fixture.
    assert api.get("/plans", headers=headers).json()["plans"] == []


def test_purchase_turn_replay_does_not_duplicate_draft_and_is_scoped_to_bearer(demo):
    api, url = demo
    headers, profile = _open(api, "standard")
    other_headers, other_profile = _open(api, "standard")
    body = _body(profile, _PURCHASE)
    first = api.post("/agent/turns", headers=headers, json=body)
    assert first.status_code == 200, first.text
    assert api.post("/agent/turns", headers=headers, json=body).json() == first.json()
    assert _count(url, drafts) == _count(url, scenarios) == 1
    assert api.post(
        "/agent/turns", headers=headers, json=body | {"input_text": "Xem lại hồ sơ"}
    ).status_code == 409
    assert api.post("/agent/turns", headers=other_headers, json=body).status_code == 409
    other = api.post(
        "/agent/turns", headers=other_headers, json=body | {"snapshot_id": other_profile["snapshot_id"]}
    )
    assert other.status_code == 200, other.text
    assert _event(other.json(), "ui.draft")["draft_id"] != _event(first.json(), "ui.draft")["draft_id"]
    _replace_profile(api, headers, profile)
    assert api.post("/agent/turns", headers=headers, json=body).status_code == 409
    assert api.get("/plans", headers=headers).json()["plans"] == []


def test_concurrent_delivery_reserves_one_execution_and_replays_the_receipt(demo, monkeypatch):
    api, _ = demo
    headers, profile = _open(api, "standard")
    entered = Event()
    release = Event()
    calls = []

    def planner(question, *, as_of):
        calls.append(question)
        entered.set()
        assert release.wait(5)
        return SemanticQuery.model_validate({"operation": "count"} | _OCTOBER)

    monkeypatch.setattr(app_module, "plan_semantic_question", planner)
    body = _body(profile, "Tra cứu: Tháng 10/2026 có bao nhiêu giao dịch?")
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(api.post, "/agent/turns", headers=headers, json=body)
        try:
            assert entered.wait(5)
            duplicate = api.post("/agent/turns", headers=headers, json=body)
            assert duplicate.status_code == 409
        finally:
            release.set()
        first = pending.result(timeout=5)
    assert first.status_code == 200, first.text
    assert api.post("/agent/turns", headers=headers, json=body).json() == first.json()
    assert len(calls) == 1
