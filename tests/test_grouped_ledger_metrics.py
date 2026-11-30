"""HTTP and registry checks for grouped synthetic-ledger expense metrics."""

from collections import defaultdict

import pytest
from fastapi.testclient import TestClient
from fintwin.app import create_app


def _client(tmp_path):
    return TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'grouped-ledger.db'}"))


def _session(api, profile_id):
    response = api.post("/demo/session", json={"profile_id": profile_id})
    assert response.status_code == 200
    return response.json()


def _auth(session):
    return {"Authorization": f"Bearer {session['token']}"}


def _expected_groups(transactions, group_by, start, end, category=None):
    totals = defaultdict(int)
    for row in transactions:
        if row["direction"] != "expense":
            continue
        if not start <= row["transaction_date"] <= end:
            continue
        if category is not None and row["category"] != category:
            continue
        key = row["transaction_date"] if group_by == "date" else row["category"]
        totals[key] += row["amount_vnd"]
    return [{"key": key, "value": totals[key]} for key in sorted(totals)]


@pytest.mark.parametrize("group_by", ["date", "category"])
def test_grouped_expense_routes_match_ledger_and_sort_keys(tmp_path, group_by):
    api = _client(tmp_path)
    session = _session(api, "steady_salary")
    period_start, period_end = "2026-10-01", "2026-10-31"
    history = api.get("/ledger/history", headers=_auth(session)).json()
    expected = _expected_groups(
        history["transactions"], group_by, period_start, period_end
    )

    response = api.post(
        "/tools/query-metric",
        headers=_auth(session),
        json={
            "metric": "actual_expense",
            "period": f"{period_start}:{period_end}",
            "source": "ledger",
            "group_by": group_by,
        },
    )

    assert response.status_code == 200
    result = response.json()
    assert result["group_by"] == group_by
    assert result["metric_version"] == "v1"
    assert result["groups"] == expected
    assert all(type(group["value"]) is int for group in result["groups"])
    assert [group["key"] for group in result["groups"]] == sorted(
        group["key"] for group in result["groups"]
    )
    assert sum(group["value"] for group in result["groups"]) == result["value"]
    assert result["session_id"] == session["session_id"]
    assert result["basis"] == "synthetic"
    assert result["history_scope"] == "seed_only"


def test_grouped_category_route_honors_filter_and_uses_bearer_session(tmp_path):
    api = _client(tmp_path)
    first = _session(api, "steady_salary")
    other = _session(api, "tight_budget")
    period_start, period_end = "2026-10-01", "2026-10-31"
    history = api.get("/ledger/history", headers=_auth(first)).json()
    expected = _expected_groups(
        history["transactions"], "category", period_start, period_end, category="food"
    )

    response = api.post(
        "/tools/query-metric",
        headers=_auth(first),
        json={
            "metric": "actual_expense",
            "filters": {"category": "food"},
            "period": f"{period_start}:{period_end}",
            "source": "ledger",
            "group_by": "category",
            "session_id": other["session_id"],
        },
    )

    assert response.status_code == 200
    result = response.json()
    assert result["session_id"] == first["session_id"]
    assert result["groups"] == expected
    assert result["value"] == sum(group["value"] for group in expected)
    if expected:
        assert [group["key"] for group in expected] == ["food"]


def test_grouped_empty_period_returns_zero_and_empty_groups(tmp_path):
    api = _client(tmp_path)
    session = _session(api, "steady_salary")

    response = api.post(
        "/tools/query-metric",
        headers=_auth(session),
        json={
            "metric": "actual_expense",
            "period": "2027-01-01:2027-01-31",
            "source": "ledger",
            "group_by": "date",
        },
    )

    assert response.status_code == 200
    assert response.json()["value"] == 0
    assert response.json()["groups"] == []


@pytest.mark.parametrize(
    "request_overrides",
    [
        {"group_by": "week"},
        {"metric": "net_cashflow"},
        {"source": "planned"},
        {"compare": "previous_month"},
    ],
)
def test_grouping_rejects_unsupported_dimension_metric_source_or_compare(
    tmp_path, request_overrides
):
    api = _client(tmp_path)
    session = _session(api, "standard")
    request = {
        "metric": "actual_expense",
        "period": "2026-10-01:2026-10-31",
        "source": "ledger",
        "group_by": "category",
    }
    request.update(request_overrides)

    response = api.post(
        "/tools/query-metric", headers=_auth(session), json=request
    )

    assert response.status_code == 422


def test_omitting_group_by_keeps_scalar_response_shape(tmp_path):
    api = _client(tmp_path)
    session = _session(api, "steady_salary")

    response = api.post(
        "/tools/query-metric",
        headers=_auth(session),
        json={
            "metric": "actual_expense",
            "period": "2026-10-01:2026-10-31",
            "source": "ledger",
        },
    )

    assert response.status_code == 200
    assert set(response.json()) == {
        "session_id",
        "snapshot_id",
        "metric",
        "metric_version",
        "value",
        "unit",
        "period",
        "period_start",
        "period_end",
        "filters",
        "compare_period",
        "compare_value",
        "delta",
        "source",
        "basis",
        "seed_version",
        "history_scope",
    }
    assert response.json()["metric_version"] == "v1"
    assert response.json()["history_scope"] == "seed_only"

    planned = api.post(
        "/tools/query-metric",
        headers=_auth(session),
        json={
            "metric": "net_cashflow",
            "period": "2026-10-01:2026-10-31",
            "source": "planned",
        },
    )
    assert planned.status_code == 200
    assert "history_scope" not in planned.json()
