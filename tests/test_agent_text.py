import hashlib
import re
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import fintwin.app as app_module
import pytest
from fastapi.testclient import TestClient
from fintwin.agent.vi_format import format_date, format_vnd
from fintwin.app import create_app
from fintwin.db_schema import (
    cashflow_items,
    drafts,
    financial_snapshots,
    goals,
    plans,
    scenarios,
    sessions,
)
from sqlalchemy import create_engine, func, select


def _db_url(tmp_path):
    return f"sqlite+pysqlite:///{tmp_path / 'agent-text.db'}"


def _open_session(api, profile_id="standard"):
    created = api.post("/demo/session", json={"profile_id": profile_id}).json()
    return created, {"Authorization": f"Bearer {created['token']}"}


def _turn(api, headers, profile, input_text, **extra):
    return api.post(
        "/agent/turns",
        headers=headers,
        json={"input_text": input_text, "snapshot_id": profile["snapshot_id"], **extra},
    )


def _count_rows(url, table, session_id):
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return connection.execute(
                select(func.count()).select_from(table).where(table.c.session_id == session_id)
            ).scalar_one()
    finally:
        engine.dispose()


def test_agent_turn_requires_bearer_and_rejects_stale_or_identity_input(tmp_path):
    api = TestClient(create_app(_db_url(tmp_path)))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()
    body = {"input_text": "Tôi còn bao nhiêu tiền có thể chi an toàn?", "snapshot_id": profile["snapshot_id"]}

    assert api.post("/agent/turns", json=body).status_code == 401
    stale = api.post(
        "/agent/turns",
        headers=headers,
        json=body | {"snapshot_id": "another-session-snapshot"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"].startswith("snapshot_id is stale")

    identity_in_body = api.post(
        "/agent/turns",
        headers=headers,
        json=body | {"session_id": created["session_id"]},
    )
    assert identity_in_body.status_code == 422
    assert api.post(
        "/agent/turns",
        headers=headers,
        json=body | {"input_text": " "},
    ).status_code == 422
    assert api.post(
        "/agent/turns",
        headers=headers,
        json=body | {"input_text": "x" * 2_001},
    ).status_code == 422


def test_agent_turn_uses_only_authenticated_session(tmp_path):
    api = TestClient(create_app(_db_url(tmp_path)))
    first, first_headers = _open_session(api, "standard")
    _, second_headers = _open_session(api, "tight_budget")
    first_profile = api.get("/profile", headers=first_headers).json()
    second_profile = api.get("/profile", headers=second_headers).json()

    cross_session = _turn(
        api,
        second_headers,
        first_profile,
        "Tôi còn bao nhiêu tiền có thể chi an toàn?",
    )
    assert cross_session.status_code == 409

    own_turn = _turn(
        api,
        second_headers,
        second_profile,
        "Tôi còn bao nhiêu tiền có thể chi an toàn?",
    )
    assert own_turn.status_code == 200
    response = own_turn.json()
    assert response["session_id"] != first["session_id"]
    assert response["snapshot_id"] == second_profile["snapshot_id"]
    assert response["events"][0]["payload"]["summary"]["balance_vnd"] == second_profile["balance_vnd"]


def test_agent_turn_rate_limit_is_scoped_to_authenticated_session(tmp_path, monkeypatch):
    monkeypatch.setenv("FINTWIN_AGENT_TURN_RATE_LIMIT", "1")
    monkeypatch.setenv("FINTWIN_AGENT_TURN_RATE_WINDOW_S", "60")
    api = TestClient(create_app(_db_url(tmp_path)))
    _, first_headers = _open_session(api)
    _, second_headers = _open_session(api)
    first_profile = api.get("/profile", headers=first_headers).json()
    second_profile = api.get("/profile", headers=second_headers).json()

    greeting = _turn(api, first_headers, first_profile, "Xin chào")
    assert greeting.status_code == 200
    assert greeting.json()["assistant_text"].startswith("Chào bạn!")
    assert greeting.json()["events"] == []
    assert _turn(api, first_headers, first_profile, "Xin chào").status_code == 429
    assert _turn(api, second_headers, second_profile, "Xin chào").status_code == 200


@pytest.mark.parametrize("input_text", ["hi", "Hello!", "hey", "Chào bạn", "Alo"])
def test_short_greeting_is_parsed_without_llm_or_financial_tools(tmp_path, input_text):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url, intent_interpreter=None))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()

    response = _turn(api, headers, profile, input_text)

    assert response.status_code == 200
    assert response.json()["assistant_text"].startswith("Chào bạn!")
    assert response.json()["events"] == []
    assert _count_rows(url, scenarios, created["session_id"]) == 0
    assert _count_rows(url, drafts, created["session_id"]) == 0


def test_summary_event_uses_backend_numbers_and_server_event_envelope(tmp_path):
    api = TestClient(create_app(_db_url(tmp_path)))
    created, headers = _open_session(api, "tight_budget")
    profile = api.get("/profile", headers=headers).json()
    horizon = profile["as_of"]
    backend_result = api.post(
        "/tools/financial-summary",
        headers=headers,
        json={"horizon_date": horizon},
    ).json()

    response = _turn(api, headers, profile, "Mình có thể chi an toàn bao nhiêu?")
    assert response.status_code == 200
    turn = response.json()
    assert turn["schema_version"] == 1
    assert turn["session_id"] == created["session_id"]
    assert turn["snapshot_id"] == profile["snapshot_id"]
    assert isinstance(turn["turn_id"], int) and turn["turn_id"] >= 1
    assert format_date(date.fromisoformat(horizon), channel="text") in turn["assistant_text"]
    assert len(turn["events"]) == 1

    event = turn["events"][0]
    assert event["schema_version"] == 1
    assert event["session_id"] == created["session_id"]
    assert event["turn_id"] == turn["turn_id"]
    assert event["snapshot_id"] == profile["snapshot_id"]
    assert event["tool_call_id"]
    assert event["type"] == "ui.cashflow"
    payload = event["payload"]
    assert payload["source"] == "financial_summary"
    assert payload["snapshot_id"] == backend_result["snapshot_id"]
    assert payload["horizon_date"] == horizon
    assert payload["reserve_vnd"] == backend_result["reserve_vnd"]
    assert payload["series"] == backend_result["series"]
    assert payload["summary"] == {
        "as_of": backend_result["as_of"],
        "balance_vnd": backend_result["balance_vnd"],
        "available_vnd": backend_result["available_vnd"],
        "shortfall_vnd": backend_result["shortfall_vnd"],
        "minimum_balance_vnd": backend_result["minimum_balance_vnd"],
    }


def test_historical_expense_reads_explicit_covered_ledger_month(tmp_path):
    api = TestClient(create_app(_db_url(tmp_path)))
    created, headers = _open_session(api, "standard")
    profile = api.get("/profile", headers=headers).json()
    expected = api.post(
        "/tools/query-metric",
        headers=headers,
        json={
            "metric": "actual_expense",
            "source": "ledger",
            "period": "2026-10-01:2026-10-31",
        },
    ).json()

    response = _turn(
        api,
        headers,
        profile,
        "Tổng chi tiêu thực tế tháng 10/2026 là bao nhiêu?",
    )
    assert response.status_code == 200
    turn = response.json()
    assert turn["snapshot_id"] == profile["snapshot_id"]
    assert turn["events"] == []
    assert f"{expected['value']:,} VND" in turn["assistant_text"]
    assert "mô phỏng" in turn["assistant_text"]
    assert _count_rows(_db_url(tmp_path), scenarios, created["session_id"]) == 0
    assert _count_rows(_db_url(tmp_path), drafts, created["session_id"]) == 0


def test_historical_expense_outside_ledger_coverage_does_not_claim_zero(tmp_path):
    api = TestClient(create_app(_db_url(tmp_path)))
    _, headers = _open_session(api, "standard")
    profile = api.get("/profile", headers=headers).json()

    response = _turn(
        api,
        headers,
        profile,
        "Tổng chi tiêu thực tế tháng 01/2020 là bao nhiêu?",
    )
    assert response.status_code == 200
    turn = response.json()
    assert turn["events"] == []
    assert "ngoài phạm vi dữ liệu giao dịch tổng hợp" in turn["assistant_text"]
    assert "VND" not in turn["assistant_text"]


def test_historical_expense_without_ledger_clarifies_without_a_number(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    engine = create_engine(url)
    session_id = "legacy-agent-session"
    snapshot_id = "legacy-agent-snapshot"
    token = "legacy-agent-token"
    with engine.begin() as connection:
        connection.execute(
            sessions.insert().values(
                id=session_id,
                token_hash=hashlib.sha256(token.encode()).hexdigest(),
                version=1,
                status="active",
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
        connection.execute(
            financial_snapshots.insert().values(
                id=snapshot_id,
                session_id=session_id,
                version=1,
                as_of_date=date(2026, 11, 28),
                balance_vnd=1_000_000,
                reserve_vnd=0,
            )
        )
        connection.execute(
            sessions.update()
            .where(sessions.c.id == session_id)
            .values(current_snapshot_id=snapshot_id)
        )

    response = api.post(
        "/agent/turns",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "input_text": "Tháng 10/2026 đã chi bao nhiêu?",
            "snapshot_id": snapshot_id,
        },
    )
    engine.dispose()

    assert response.status_code == 200
    turn = response.json()
    assert turn["events"] == []
    assert "không có lịch sử giao dịch tổng hợp" in turn["assistant_text"]
    assert "VND" not in turn["assistant_text"]


def test_historical_expense_requires_one_explicit_month_and_year(tmp_path):
    api = TestClient(create_app(_db_url(tmp_path)))
    _, headers = _open_session(api, "standard")
    profile = api.get("/profile", headers=headers).json()

    response = _turn(api, headers, profile, "Tổng chi tiêu thực tế là bao nhiêu?")
    assert response.status_code == 200
    assert response.json()["events"] == []
    assert "nêu rõ một tháng và năm" in response.json()["assistant_text"]


def test_safe_to_spend_phrase_is_not_captured_as_historical_expense(tmp_path):
    api = TestClient(create_app(_db_url(tmp_path)))
    _, headers = _open_session(api, "standard")
    profile = api.get("/profile", headers=headers).json()

    response = _turn(api, headers, profile, "Mình có thể chi bao nhiêu an toàn?")
    assert response.status_code == 200
    turn = response.json()
    assert [event["payload"]["source"] for event in turn["events"]] == ["financial_summary"]
    assert "mức có thể chi an toàn" in turn["assistant_text"]
    assert "chi tiêu thực tế" not in turn["assistant_text"]


def test_explicit_30_day_summary_uses_snapshot_as_of_plus_30(tmp_path):
    api = TestClient(create_app(_db_url(tmp_path)))
    _, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()
    as_of = date.fromisoformat(profile["as_of"])
    prompts_and_horizons = [
        ("Mức chi an toàn trong 30 ngày tới là bao nhiêu?", as_of + timedelta(days=30)),
        ("Mức chi an toàn trong 3 tháng tới là bao nhiêu?", date(2027, 2, 28)),
        ("Số dư thấp nhất từ nay đến hết năm sau là bao nhiêu?", date(2027, 12, 31)),
        ("Tính tổng quan an toàn đến ngày 2027-01-31", date(2027, 1, 31)),
    ]
    for prompt, expected_horizon in prompts_and_horizons:
        expected = api.post(
            "/tools/financial-summary",
            headers=headers,
            json={"horizon_date": expected_horizon.isoformat()},
        ).json()
        response = _turn(api, headers, profile, prompt)
        assert response.status_code == 200
        turn = response.json()
        assert format_date(expected_horizon, channel="text") in turn["assistant_text"]
        payload = turn["events"][0]["payload"]
        assert payload["horizon_date"] == expected_horizon.isoformat()
        assert payload["series"] == expected["series"]
        assert (
            payload["summary"]["available_vnd"]
            == expected["available_vnd"]
        )
        if prompt == "Mức chi an toàn trong 30 ngày tới là bao nhiêu?":
            assert date.fromisoformat(payload["series"][-1]["date"]) < expected_horizon


@pytest.mark.parametrize(
    "prompt",
    [
        "Tính tổng quan an toàn đến ngày 2026-13-40",
        "Tính tổng quan an toàn đến ngày 2026-2-3",
    ],
)
def test_malformed_iso_horizon_clarifies_instead_of_using_as_of(tmp_path, prompt):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()

    response = _turn(api, headers, profile, prompt)
    assert response.status_code == 200
    turn = response.json()
    assert turn["events"] == []
    assert "Ngày tính đến không hợp lệ" in turn["assistant_text"]
    assert profile["as_of"] not in turn["assistant_text"]
    assert _count_rows(url, scenarios, created["session_id"]) == 0
    assert _count_rows(url, drafts, created["session_id"]) == 0


def test_out_of_range_relative_horizon_clarifies_instead_of_using_as_of(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()

    response = _turn(
        api,
        headers,
        profile,
        "Mức chi an toàn trong 3651 ngày tới là bao nhiêu?",
    )
    assert response.status_code == 200
    turn = response.json()
    assert turn["events"] == []
    assert "Ngày tính đến không hợp lệ" in turn["assistant_text"]
    assert profile["as_of"] not in turn["assistant_text"]
    assert _count_rows(url, scenarios, created["session_id"]) == 0
    assert _count_rows(url, drafts, created["session_id"]) == 0


def test_stated_cash_is_not_used_as_purchase_price_or_zero_fee_installment(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()

    response = _turn(api, headers, profile, "Toi co 5 trieu, len ke hoach mua dien thoai")

    assert response.status_code == 200
    turn = response.json()
    assert [event["type"] for event in turn["events"]] == ["ui.comparison"]
    assert "Giả định minh bạch" in turn["assistant_text"]
    assert "trả góp 6 tháng" in turn["assistant_text"]
    assert format_vnd(5_000_000, channel="text") in turn["assistant_text"]
    assert format_date(date.fromisoformat(profile["as_of"]), channel="text") in turn["assistant_text"]
    assert "chưa tạo bản nháp" in turn["assistant_text"].casefold()
    assert _count_rows(url, scenarios, created["session_id"]) == 2
    assert turn["events"] == []
    assert "tiền bạn đang có" in turn["assistant_text"]
    assert "chưa phải giá" in turn["assistant_text"]
    assert "phí 0 VND" not in turn["assistant_text"]
    assert _count_rows(url, scenarios, created["session_id"]) == 0
    assert _count_rows(url, drafts, created["session_id"]) == 0
    assert _count_rows(url, plans, created["session_id"]) == 0


def test_purchase_reply_money_matches_cashflow_scenario_payload(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()

    response = _turn(api, headers, profile, "Mua laptop 25 triệu trả thẳng")

    assert response.status_code == 200
    turn = response.json()
    assert [event["type"] for event in turn["events"]] == ["ui.cashflow"]
    scenario = turn["events"][0]["payload"]["scenario"]
    assert scenario["amount_vnd"] == 25_000_000
    allowed_money = {
        format_vnd(scenario[key], channel="text")
        for key in (
            "amount_vnd",
            "total_cost_vnd",
            "fees_vnd",
            "minimum_balance_vnd",
            "reserve_shortfall_vnd",
        )
    }
    money_figures = re.findall(r"(?<![\d.])-?\d(?:[\d.]*\d)? đồng", turn["assistant_text"])
    assert money_figures
    assert set(money_figures) <= allowed_money
    assert _count_rows(url, drafts, created["session_id"]) == 0
    assert _count_rows(url, plans, created["session_id"]) == 0


def test_missing_purchase_parameters_clarify_without_any_write(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()

    response = _turn(api, headers, profile, "Mô phỏng mua laptop trả góp 25 triệu")
    assert response.status_code == 200
    turn = response.json()
    assert turn["events"] == []
    # Defaults policy: dates the user did not mention are defaulted and
    # announced with the result; the term and the fee are still required, one
    # question per turn (term first, then fee).
    assert "số tháng trả góp" in turn["assistant_text"]
    assert "tổng phí trả góp" not in turn["assistant_text"]
    fee_question = _turn(api, headers, profile, "12 tháng").json()
    assert fee_question["events"] == []
    assert "tổng phí trả góp" in fee_question["assistant_text"]
    assert _count_rows(url, scenarios, created["session_id"]) == 0
    assert _count_rows(url, drafts, created["session_id"]) == 0
    assert _count_rows(url, plans, created["session_id"]) == 0

    invalid_amount = _turn(
        api,
        headers,
        profile,
        "Mô phỏng mua laptop 0 đồng trả thẳng ngày 2026-11-28 đến 2026-11-30",
    )
    assert invalid_amount.status_code == 200
    assert invalid_amount.json()["events"] == []
    assert "số tiền mua bằng VND" in invalid_amount.json()["assistant_text"]
    assert _count_rows(url, scenarios, created["session_id"]) == 0
    assert _count_rows(url, drafts, created["session_id"]) == 0


def test_unsupported_text_clarifies_and_does_not_route_or_write(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()

    response = _turn(api, headers, profile, "Bitcoin ngày mai sẽ tăng bao nhiêu?")
    assert response.status_code == 200
    turn = response.json()
    assert "chưa hiểu ý bạn" in turn["assistant_text"]
    assert turn["events"] == []
    assert _count_rows(url, scenarios, created["session_id"]) == 0
    assert _count_rows(url, drafts, created["session_id"]) == 0


def test_plan_draft_uses_existing_draft_path_and_never_commits(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()

    response = _turn(
        api,
        headers,
        profile,
        "Tạo bản nháp mô phỏng mua laptop 25 triệu trả thẳng ngày 2026-11-28 đến 2026-11-30",
    )
    assert response.status_code == 200
    turn = response.json()
    assert "Chưa có gì được lưu thành kế hoạch" in turn["assistant_text"]
    assert [event["type"] for event in turn["events"]] == ["ui.cashflow", "ui.draft"]
    assert turn["events"][0]["payload"]["source"] == "simulate_purchase"
    draft_payload = turn["events"][1]["payload"]
    assert draft_payload["status"] == "pending"
    assert draft_payload["base_snapshot_id"] == profile["snapshot_id"]
    assert draft_payload["preview"]["scenario_id"]
    assert api.get("/profile", headers=headers).json()["snapshot_id"] == profile["snapshot_id"]
    assert api.get("/plans", headers=headers).json()["plans"] == []
    assert _count_rows(url, drafts, created["session_id"]) == 1
    assert _count_rows(url, scenarios, created["session_id"]) == 1
    assert _count_rows(url, plans, created["session_id"]) == 0


def test_changed_snapshot_during_purchase_tool_rejects_stale_scenario(tmp_path, monkeypatch):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    created, headers = _open_session(api)
    profile = api.get("/profile", headers=headers).json()
    parse_original = app_module.parse_text_intent
    snapshot_changed = False

    def change_snapshot_then_parse(text, *, as_of):
        nonlocal snapshot_changed
        if not snapshot_changed:
            snapshot_changed = True
            engine = create_engine(url)
            try:
                with engine.connect() as connection:
                    old_snapshot = connection.execute(
                        select(financial_snapshots).where(
                            financial_snapshots.c.id == profile["snapshot_id"]
                        )
                    ).first()
                    old_items = connection.execute(
                        select(cashflow_items).where(
                            cashflow_items.c.snapshot_id == profile["snapshot_id"]
                        )
                    ).all()
                    old_goals = connection.execute(
                        select(goals).where(goals.c.snapshot_id == profile["snapshot_id"])
                    ).all()
                new_snapshot_id = str(uuid4())
                with engine.begin() as connection:
                    snapshot_values = dict(old_snapshot._mapping)
                    snapshot_values.update(
                        id=new_snapshot_id,
                        version=profile["version"] + 1,
                    )
                    connection.execute(financial_snapshots.insert().values(**snapshot_values))
                    for row in old_items:
                        item_values = dict(row._mapping)
                        item_values.update(id=str(uuid4()), snapshot_id=new_snapshot_id)
                        connection.execute(cashflow_items.insert().values(**item_values))
                    for row in old_goals:
                        goal_values = dict(row._mapping)
                        goal_values.update(id=str(uuid4()), snapshot_id=new_snapshot_id)
                        connection.execute(goals.insert().values(**goal_values))
                    connection.execute(
                        sessions.update()
                        .where(sessions.c.id == created["session_id"])
                        .values(
                            version=profile["version"] + 1,
                            current_snapshot_id=new_snapshot_id,
                        )
                    )
            finally:
                engine.dispose()
        return parse_original(text, as_of=as_of)

    monkeypatch.setattr(app_module, "parse_text_intent", change_snapshot_then_parse)
    response = _turn(
        api,
        headers,
        profile,
        "Tạo bản nháp mô phỏng mua laptop 25 triệu trả thẳng ngày 2026-11-28 đến 2026-11-30",
    )
    assert response.status_code == 409
    assert "snapshot changed" in response.json()["detail"]
    # The simulate tool may persist its calculation, but no stale plan draft
    # or UI event is created/returned against the original snapshot.
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            pending_plan_drafts = connection.execute(
                select(func.count())
                .select_from(drafts)
                .where(drafts.c.session_id == created["session_id"], drafts.c.kind == "plan")
            ).scalar_one()
    finally:
        engine.dispose()
    assert pending_plan_drafts == 0
    assert _count_rows(url, plans, created["session_id"]) == 0
