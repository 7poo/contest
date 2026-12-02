from __future__ import annotations

import calendar
from datetime import date, timedelta

from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.db_schema import agent_workflows, drafts, plans, scenarios
from sqlalchemy import create_engine, func, select


def _db_url(tmp_path):
    return f"sqlite+pysqlite:///{tmp_path / 'agent-planning.db'}"


def _open_session(api):
    created = api.post("/demo/session", json={"profile_id": "steady_salary"}).json()
    return created, {"Authorization": f"Bearer {created['token']}"}


def _turn(api, headers, profile, text, *, workflow=None):
    payload = {"input_text": text, "snapshot_id": profile["snapshot_id"]}
    if workflow is not None:
        payload.update(
            workflow_id=workflow["workflow_id"],
            workflow_revision=workflow["workflow_revision"],
        )
    return api.post("/agent/turns", headers=headers, json=payload)


def _valid_horizon(profile):
    as_of = date.fromisoformat(profile["as_of"])
    next_month = (as_of.replace(day=28) + timedelta(days=4)).replace(day=1)
    month_end = next_month.replace(day=calendar.monthrange(next_month.year, next_month.month)[1])
    required = [month_end, *(date.fromisoformat(goal["deadline"]) for goal in profile["goals"])]
    return max(required).isoformat()


def _count(url, table, session_id):
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return connection.execute(
                select(func.count()).select_from(table).where(table.c.session_id == session_id)
            ).scalar_one()
    finally:
        engine.dispose()


def test_planning_start_and_goal_clarification_persist_only_typed_fields(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()

    started = _turn(api, headers, profile, "Lập kế hoạch tài chính của tôi")
    assert started.status_code == 200
    start_body = started.json()
    assert all(goal["name"] in start_body["assistant_text"] for goal in profile["goals"][:3])
    assert start_body["events"] == []
    assert start_body["workflow"]["status"] == "collecting"
    assert start_body["workflow"]["missing_fields"] == ["goal", "horizon_date"]
    assert start_body["workflow_id"]
    assert start_body["workflow_revision"] == 0

    selected = _turn(
        api,
        headers,
        profile,
        "Ưu tiên mục tiêu Emergency fund",
        workflow=start_body,
    )
    assert selected.status_code == 200
    selected_body = selected.json()
    assert selected_body["workflow_revision"] == 1
    assert selected_body["workflow"]["missing_fields"] == ["horizon_date"]
    assert selected_body["events"] == []
    assert "Emergency fund" in selected_body["assistant_text"]
    assert "ngày tính đến" in selected_body["assistant_text"]
    assert _count(url, scenarios, created["session_id"]) == 0
    assert _count(url, drafts, created["session_id"]) == 0

    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            row = connection.execute(
                select(agent_workflows.c.state_json).where(
                    agent_workflows.c.session_id == created["session_id"]
                )
            ).one()
        serialized = str(row.state_json)
        assert "Ưu tiên mục tiêu Emergency fund" not in serialized
        assert "input_text" not in serialized
        assert selected_body["workflow"]["selected_goal_id"]
    finally:
        engine.dispose()


def test_planning_comparison_revisions_stale_options_draft_confirm_replay_and_reload(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()
    horizon = _valid_horizon(profile)

    started = _turn(api, headers, profile, "Lập kế hoạch tài chính của tôi").json()
    comparison_response = _turn(
        api,
        headers,
        profile,
        f"Ưu tiên mục tiêu Emergency fund, đến ngày {horizon}",
        workflow=started,
    )
    assert comparison_response.status_code == 200
    comparison = comparison_response.json()
    assert comparison["workflow"]["status"] == "comparison_ready"
    assert comparison["workflow_revision"] == 1
    assert comparison["workflow"]["missing_fields"] == []
    assert len(comparison["workflow"]["scenario_ids"]) == 2
    event = comparison["events"][0]
    assert event["type"] == "ui.comparison"
    assert event["payload"]["workflow_id"] == comparison["workflow_id"]
    assert event["payload"]["workflow_revision"] == comparison["workflow_revision"]
    assert len(event["payload"]["options"]) == 2
    assert len(event["payload"]["allocation_deltas"]) == len(profile["goals"])
    assert "không phải mức góp hàng tháng" in comparison["assistant_text"]
    assert "stress tháng" in comparison["assistant_text"]

    profile_goals = {goal["id"]: goal for goal in profile["goals"]}
    for option in event["payload"]["options"]:
        output = option["planning_output"]
        assert output["allocation_timing"] == "goal_deadline_lump_sum"
        assert isinstance(output["draft_eligible"], bool)
        assert {goal["goal_id"] for goal in output["goals"]} == set(profile_goals)
        for goal in output["goals"]:
            profile_goal = profile_goals[goal["goal_id"]]
            assert goal["funded_at_deadline_vnd"] == (
                goal["already_funded_vnd"] + goal["new_allocation_vnd"]
            )
            assert goal["remaining_gap_vnd"] == (
                profile_goal["target_vnd"] - goal["funded_at_deadline_vnd"]
            )
            assert goal["deadline"] == profile_goal["deadline"]
        for path in ("planned", "stress"):
            assert set(output[path]) == {"before_allocation", "after_allocation"} | (
                {"forecast_month_start"} if path == "stress" else set()
            )
            before = output[path]["before_allocation"]
            after = output[path]["after_allocation"]
            for summary in (before, after):
                assert date.fromisoformat(summary["minimum_balance_date"])
                assert summary["reserve_shortfall_vnd"] == max(
                    0, profile["reserve_vnd"] - summary["minimum_balance_vnd"]
                )
            assert after["minimum_balance_vnd"] <= before["minimum_balance_vnd"]
        assert option["result"]["forecast_stress_breach"] is (
            output["stress"]["before_allocation"]["reserve_shortfall_vnd"] > 0
        )
        assert output["draft_eligible"] is (
            option["result"]["feasible"]
            and output["planned"]["after_allocation"]["reserve_shortfall_vnd"] == 0
            and output["stress"]["after_allocation"]["reserve_shortfall_vnd"] == 0
        )

    deltas = {item["goal_id"]: item for item in event["payload"]["allocation_deltas"]}
    options_by_goal = [
        {goal["goal_id"]: goal["new_allocation_vnd"] for goal in option["planning_output"]["goals"]}
        for option in event["payload"]["options"]
    ]
    for goal_id, delta in deltas.items():
        assert delta["baseline_option_vnd"] == options_by_goal[0][goal_id]
        assert delta["changed_priority_option_vnd"] == options_by_goal[1][goal_id]
        assert delta["delta_vnd"] == options_by_goal[1][goal_id] - options_by_goal[0][goal_id]

    forecast = comparison["workflow"]["forecast"]
    expected_risk_month_start = (
        date.fromisoformat(profile["as_of"]).replace(day=28) + timedelta(days=4)
    ).replace(day=1)
    assert forecast["basis"] == "synthetic"
    assert forecast["source_table"] == "ledger_transactions"
    assert forecast["model_version"] == "rolling_median_3m_v2"
    assert forecast["history_scope"] == "seed_only"
    assert len(forecast["training_months"]) == 3
    assert forecast["risk_month_start"] == expected_risk_month_start.isoformat()
    assert forecast["risk_month_end"] == (
        expected_risk_month_start.replace(
            day=calendar.monthrange(expected_risk_month_start.year, expected_risk_month_start.month)[1]
        ).isoformat()
    )
    for option in event["payload"]["options"]:
        assert option["assumptions"]["forecast"] == forecast
        assert option["result"]["forecast_risk_checked"] is True
        assert option["result"]["forecast_month_start"] == forecast["risk_month_start"]

    old_option = event["payload"]["options"][0]["scenario_id"]
    changed = _turn(
        api,
        headers,
        profile,
        "Ưu tiên mục tiêu Annual travel",
        workflow=comparison,
    )
    assert changed.status_code == 200
    changed_body = changed.json()
    assert changed_body["workflow_revision"] == 2
    assert changed_body["workflow"]["selected_goal_id"] != comparison["workflow"]["selected_goal_id"]
    assert set(changed_body["workflow"]["scenario_ids"]).isdisjoint(
        comparison["workflow"]["scenario_ids"]
    )
    assert [event["type"] for event in changed_body["events"]] == ["ui.comparison"]
    changed_comparison = changed_body["events"][0]["payload"]
    changed_options_by_goal = [
        {goal["goal_id"]: goal["new_allocation_vnd"] for goal in option["planning_output"]["goals"]}
        for option in changed_comparison["options"]
    ]
    for delta in changed_comparison["allocation_deltas"]:
        assert delta["delta_vnd"] == (
            changed_options_by_goal[1][delta["goal_id"]]
            - changed_options_by_goal[0][delta["goal_id"]]
        )
    assert "PA 1 dòng tiền dự kiến" in changed_body["assistant_text"]
    assert "PA 2 stress tháng" in changed_body["assistant_text"]

    stale_draft = api.post(
        "/plans/drafts",
        headers=headers,
        json={
            "scenario_id": old_option,
            "base_snapshot_id": profile["snapshot_id"],
            "base_version": profile["version"],
        },
    )
    assert stale_draft.status_code == 409
    assert _count(url, drafts, created["session_id"]) == 0

    draft_turn = _turn(
        api,
        headers,
        profile,
        "Tạo bản nháp phương án 1",
        workflow=changed_body,
    )
    assert draft_turn.status_code == 200, draft_turn.text
    drafted = draft_turn.json()
    assert drafted["workflow"]["status"] == "awaiting_confirmation"
    assert drafted["workflow_revision"] == 3
    assert drafted["events"][0]["type"] == "ui.draft"
    draft_payload = drafted["events"][0]["payload"]
    assert draft_payload["workflow_id"] == drafted["workflow_id"]
    assert draft_payload["workflow_revision"] == drafted["workflow_revision"]
    assert draft_payload["status"] == "pending"
    assert api.get("/plans", headers=headers).json()["plans"] == []
    assert _count(url, drafts, created["session_id"]) == 1
    assert _count(url, plans, created["session_id"]) == 0
    assert api.get("/profile", headers=headers).json()["version"] == profile["version"]

    replayed_old_turn = _turn(
        api,
        headers,
        profile,
        "Tạo bản nháp phương án 2",
        workflow=changed_body,
    )
    assert replayed_old_turn.status_code == 409
    wrong_draft = api.post(
        "/plans/not-the-workflow-draft/confirm",
        headers=headers | {"Idempotency-Key": "planning-wrong-draft"},
    )
    assert wrong_draft.status_code == 404

    confirm_headers = headers | {"Idempotency-Key": "planning-confirm-exact-draft"}
    confirmed = api.post(f"/plans/{draft_payload['draft_id']}/confirm", headers=confirm_headers)
    assert confirmed.status_code == 200
    receipt = confirmed.json()
    assert receipt["draft_id"] == draft_payload["draft_id"]
    plans_after_confirm = api.get("/plans", headers=headers).json()["plans"]
    assert len(plans_after_confirm) == 1
    assert plans_after_confirm[0]["draft_id"] == receipt["draft_id"]
    replayed = api.post(f"/plans/{draft_payload['draft_id']}/confirm", headers=confirm_headers)
    assert replayed.status_code == 200
    assert replayed.json() == receipt

    reloaded_api = TestClient(create_app(url))
    assert reloaded_api.get("/plans", headers=headers).json()["plans"][0]["draft_id"] == receipt["draft_id"]
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            workflow = connection.execute(
                select(agent_workflows.c.status, agent_workflows.c.state_json).where(
                    agent_workflows.c.session_id == created["session_id"]
                )
            ).one()
        assert workflow.status == "completed"
        assert workflow.state_json["draft_id"] == receipt["draft_id"]
        assert _count(url, plans, created["session_id"]) == 1
    finally:
        engine.dispose()


def test_planning_stale_revision_and_foreign_workflow_are_409_without_side_effects(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    first, first_headers = _open_session(api)
    second, second_headers = _open_session(api)
    first_profile = api.get("/profile", headers=first_headers).json()
    second_profile = api.get("/profile", headers=second_headers).json()

    workflow = _turn(api, first_headers, first_profile, "Lập kế hoạch tài chính của tôi").json()
    stale = _turn(
        api,
        first_headers,
        first_profile,
        "Ưu tiên mục tiêu Emergency fund",
        workflow=workflow | {"workflow_revision": 9},
    )
    foreign = _turn(
        api,
        second_headers,
        second_profile,
        "Ưu tiên mục tiêu Emergency fund",
        workflow=workflow,
    )
    assert stale.status_code == 409
    assert foreign.status_code == 409
    assert _count(url, scenarios, first["session_id"]) == 0
    assert _count(url, scenarios, second["session_id"]) == 0


def test_vietnamese_planning_aliases_default_horizon_repeat_explain_and_pending_confirmation(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    _created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()
    horizon = _valid_horizon(profile)

    started = _turn(
        api,
        headers,
        profile,
        "Lập kế hoạch cho quỹ khẩn cấp và chuyến du lịch của mình.",
    ).json()
    assert started["workflow"]["horizon_date"] == horizon
    assert started["workflow"]["missing_fields"] == ["goal"]
    assert horizon in started["assistant_text"]
    assert "stress" in started["assistant_text"]

    emergency = _turn(
        api, headers, profile, "Ưu tiên quỹ khẩn cấp trước.", workflow=started
    ).json()
    assert emergency["workflow"]["status"] == "comparison_ready"
    assert "quỹ khẩn cấp" in emergency["assistant_text"]
    assert "PA 2 stress tháng" in emergency["assistant_text"]

    repeated = _turn(api, headers, profile, "Nhắc lại.", workflow=emergency).json()
    assert repeated["assistant_text"] == emergency["assistant_text"]
    assert repeated["workflow_revision"] == emergency["workflow_revision"]
    assert repeated["events"] == []

    explained = _turn(
        api, headers, profile, "Số đó tính thế nào?", workflow=emergency
    ).json()
    assert "phân bổ" in explained["assistant_text"]
    assert "dự phòng" in explained["assistant_text"]
    allocation_explained = _turn(
        api, headers, profile, "Khoản phân bổ tính thế nào?", workflow=explained
    ).json()
    assert "PA2 trừ PA1" in allocation_explained["assistant_text"]
    assert allocation_explained["workflow_revision"] == emergency["workflow_revision"]
    reserve_explained = _turn(
        api, headers, profile, "Dự phòng tính thế nào?", workflow=allocation_explained
    ).json()
    assert "Thiếu sàn bằng mức dự trữ" in reserve_explained["assistant_text"]
    assert reserve_explained["workflow_revision"] == emergency["workflow_revision"]
    horizon_mention = _turn(
        api,
        headers,
        profile,
        f"Tính đến ngày kết thúc {horizon}",
        workflow=reserve_explained,
    ).json()
    assert "dừng" not in horizon_mention["assistant_text"].casefold()
    assert explained["workflow_revision"] == emergency["workflow_revision"]
    assert explained["events"] == []

    travel = _turn(
        api, headers, profile, "Khoan, nếu ưu tiên du lịch thì sao?", workflow=emergency
    ).json()
    assert travel["workflow"]["selected_goal_id"] != emergency["workflow"]["selected_goal_id"]
    assert "du lịch" in travel["assistant_text"]

    option_two = travel["events"][0]["payload"]["options"][1]
    named_draft = _turn(
        api,
        headers,
        profile,
        "Lấy phương án ưu tiên du lịch, tạo nháp giúp mình.",
        workflow=travel,
    )
    assert named_draft.status_code == 200
    draft_body = named_draft.json()
    if option_two["planning_output"]["draft_eligible"]:
        assert draft_body["workflow"]["status"] == "awaiting_confirmation"
        assert [event["type"] for event in draft_body["events"]] == ["ui.draft"]
    else:
        assert draft_body["workflow"]["status"] == "comparison_ready"
        assert "PA 2" in draft_body["assistant_text"]
        draft_body = _turn(
            api, headers, profile, "Tạo bản nháp phương án 1.", workflow=draft_body
        ).json()
        assert draft_body["workflow"]["status"] == "awaiting_confirmation"

    draft_id = draft_body["events"][0]["payload"]["draft_id"]
    spoken_confirm = _turn(
        api, headers, profile, "Đồng ý, lưu luôn.", workflow=draft_body
    ).json()
    assert "chưa lưu kế hoạch" in spoken_confirm["assistant_text"].casefold()
    assert spoken_confirm["workflow"]["status"] == "awaiting_confirmation"
    assert spoken_confirm["workflow"]["draft_id"] == draft_id
    assert spoken_confirm["events"] == []
    assert api.get("/plans", headers=headers).json()["plans"] == []

    stopped = _turn(
        api, headers, profile, "Dừng ở đây.", workflow=spoken_confirm
    ).json()
    assert "chờ bạn xác nhận" in stopped["assistant_text"]
    assert stopped["workflow"]["draft_id"] == draft_id
    assert stopped["workflow"]["status"] == "awaiting_confirmation"


def test_planning_keeps_goal_when_date_needs_correction(tmp_path):
    api = TestClient(create_app(_db_url(tmp_path), intent_interpreter=None))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()
    started = _turn(api, headers, profile, "Lập kế hoạch tài chính của tôi").json()

    invalid = _turn(
        api, headers, profile, "Ưu tiên mục tiêu Emergency fund đến 2026-01-01", workflow=started,
    ).json()
    goal_id = next(goal["id"] for goal in profile["goals"] if goal["name"] == "Emergency fund")
    assert invalid["workflow"]["selected_goal_id"] == goal_id
    assert invalid["workflow"]["missing_fields"] == ["horizon_date"]
    assert invalid["events"] == []
    assert _count(_db_url(tmp_path), scenarios, created["session_id"]) == 0

    fixed = _turn(api, headers, profile, _valid_horizon(profile), workflow=invalid).json()
    assert fixed["workflow"]["status"] == "comparison_ready"
    assert fixed["workflow"]["selected_goal_id"] == goal_id
    assert any(event["type"] == "ui.comparison" for event in fixed["events"])

def test_goal_change_with_bad_date_invalidates_previous_comparison(tmp_path):
    api = TestClient(create_app(_db_url(tmp_path), intent_interpreter=None))
    _, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()
    started = _turn(api, headers, profile, "Lập kế hoạch tài chính của tôi").json()
    comparison = _turn(
        api, headers, profile,
        f"Ưu tiên mục tiêu Emergency fund đến {_valid_horizon(profile)}",
        workflow=started,
    ).json()
    old_scenario = comparison["workflow"]["scenario_ids"][0]
    invalid = _turn(
        api, headers, profile, "Ưu tiên mục tiêu Annual travel đến 2026-01-01",
        workflow=comparison,
    ).json()
    assert invalid["workflow_revision"] > comparison["workflow_revision"]
    assert invalid["workflow"]["status"] == "collecting"
    assert invalid["workflow"]["scenario_ids"] == []
    assert invalid["workflow"]["selected_goal_id"] == next(
        goal["id"] for goal in profile["goals"] if goal["name"] == "Annual travel"
    )
    response = api.post("/plans/drafts", headers=headers, json={
        "scenario_id": old_scenario,
        "base_snapshot_id": profile["snapshot_id"],
        "base_version": profile["version"],
    })
    assert response.status_code == 409