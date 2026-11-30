"""HTTP boundary checks for the read-only synthetic ledger tools."""

from fastapi.testclient import TestClient
from fintwin.app import create_app


def _client(tmp_path):
    return TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'ledger-tools.db'}"))


def _session(api, profile_id):
    response = api.post("/demo/session", json={"profile_id": profile_id})
    assert response.status_code == 200
    return response.json()


def _auth(session):
    return {"Authorization": f"Bearer {session['token']}"}


def test_ledger_metric_uses_authenticated_history_and_keeps_planned_default(tmp_path):
    api = _client(tmp_path)
    first = _session(api, "variable_income")
    second = _session(api, "steady_salary")
    period = "2026-10-01:2026-10-31"
    request = {"metric": "actual_expense", "period": period, "source": "ledger"}

    assert api.post("/tools/query-metric", json=request).status_code == 401
    history = api.get("/ledger/history", headers=_auth(first)).json()
    expected = sum(
        row["amount_vnd"]
        for row in history["transactions"]
        if row["direction"] == "expense" and row["transaction_date"].startswith("2026-10")
    )
    response = api.post(
        "/tools/query-metric",
        headers=_auth(first),
        json={**request, "session_id": second["session_id"]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["value"] == expected
    assert type(body["value"]) is int
    assert body["source"] == "ledger"
    assert body["basis"] == "synthetic"
    assert body["seed_version"] == history["dataset"]["seed_version"]
    assert body["session_id"] == first["session_id"]

    planned = api.post(
        "/tools/query-metric", headers=_auth(first), json={"metric": "actual_expense", "period": period}
    )
    assert planned.status_code == 200
    assert planned.json()["source"] == "planned"
    assert planned.json()["basis"] is None
    assert planned.json()["value"] == 0
    assert api.post(
        "/tools/query-metric",
        headers=_auth(first),
        json={**request, "filters": {"category": "free text"}},
    ).status_code == 422


def test_ledger_forecast_requires_bearer_and_reports_chronological_holdout(tmp_path):
    api = _client(tmp_path)
    first = _session(api, "tight_budget")
    second = _session(api, "steady_salary")

    assert api.post("/tools/forecast-ledger").status_code == 401
    response = api.post(
        "/tools/forecast-ledger", headers=_auth(first), json={"session_id": second["session_id"]}
    )
    assert response.status_code == 200
    result = response.json()
    history = api.get("/ledger/history", headers=_auth(first)).json()
    assert result["basis"] == "synthetic"
    assert result["forecast_month"] == "2026-11"
    artifact = result["artifact"]
    assert artifact["source"] == "ledger"
    assert artifact["source_table"] == "ledger_transactions"
    assert artifact["basis"] == "synthetic"
    assert artifact["seed_version"] == history["dataset"]["seed_version"]
    assert artifact["model_version"] == "rolling_median_3m_v2"
    assert artifact["history_scope"] == "seed_only"
    assert artifact["cutoff"] == "2026-10-31"
    assert artifact["horizon_start"] == "2026-11-01"
    assert artifact["horizon_end"] == "2026-11-30"
    assert artifact["coverage_start"] == "2025-11-01"
    assert artifact["coverage_end"] == "2026-10-31"
    assert artifact["training_months"] == ["2026-08", "2026-09", "2026-10"]
    assert artifact["backtest_fold_count"] == 9
    assert artifact["holdout"]["fold_count"] == 3
    assert result["predicted_net_vnd"] == (
        result["predicted_income_vnd"] - result["predicted_expense_vnd"]
    )
    folds = result["backtest"]["folds"]
    assert result["backtest"]["fold_count"] == len(folds) == 9
    assert result["backtest"]["holdout"]["fold_count"] == 3
    assert [fold["forecast_month"] for fold in folds] == sorted(
        fold["forecast_month"] for fold in folds
    )
    assert all(max(fold["training_months"]) < fold["forecast_month"] for fold in folds)
    assert [fold["split"] for fold in folds[-3:]] == ["holdout"] * 3
