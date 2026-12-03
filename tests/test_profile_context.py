"""Profile context: coherent personas, no identifier leaks, server-derived risk rules."""

import re
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.db_schema import (
    ledger_counterparties,
    ledger_extended_transaction_semantics,
    ledger_transaction_counterparties,
    ledger_transactions,
    metadata,
)
from fintwin.profile_context import (
    AssessmentInput,
    assess_profile,
    reserve_target_months,
    top_counterparties,
)
from fintwin.seed_context import CONTEXT_BY_PROFILE
from sqlalchemy import create_engine, func, select

PROFILES = ("standard", "steady_salary", "variable_income", "tight_budget")
FORBIDDEN_KEYS = {"id", "session_id", "dataset_id", "row_key", "transaction_id", "counterparty_id"}


@pytest.fixture
def api(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'context.db'}"
    app = create_app(url, intent_interpreter=None)
    with TestClient(app) as client:
        yield client, url


def _session(client, profile_id="standard", **extra):
    created = client.post("/demo/session", json={"profile_id": profile_id, **extra}).json()
    return {"Authorization": f"Bearer {created['token']}"}, created


def _keys(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from _keys(child)


def test_every_persona_has_a_context_and_the_route_requires_the_bearer(api):
    client, _ = api
    assert client.get("/profile/context").status_code == 401
    for profile_id in PROFILES:
        headers, _ = _session(client, profile_id)
        response = client.get("/profile/context", headers=headers)
        assert response.status_code == 200, profile_id
        body = response.json()
        assert body["basis"] == "synthetic"
        assert set(CONTEXT_BY_PROFILE) == set(PROFILES)
        assert body["household"]["income_stability"] in {"stable", "variable", "irregular"}


def test_context_never_returns_an_identifier(api):
    client, _ = api
    headers, created = _session(client, "steady_salary")

    body = client.get("/profile/context", headers=headers).json()

    assert not (set(_keys(body)) & FORBIDDEN_KEYS)
    assert created["session_id"] not in str(body)


def test_each_session_sees_only_its_own_persona(api):
    client, _ = api
    first, _ = _session(client, "standard")
    second, _ = _session(client, "steady_salary")

    first_body = client.get("/profile/context", headers=first).json()
    second_body = client.get("/profile/context", headers=second).json()

    assert first_body["debts"] == []
    assert [debt["kind"] for debt in second_body["debts"]] == ["mortgage"]
    assert first_body["household"] != second_body["household"]


def test_net_worth_is_balance_plus_assets_minus_debts(api):
    client, _ = api
    for profile_id in PROFILES:
        headers, _ = _session(client, profile_id)
        profile = client.get("/profile", headers=headers).json()
        body = client.get("/profile/context", headers=headers).json()

        expected = (
            profile["balance_vnd"]
            + sum(asset["value_vnd"] for asset in body["assets"])
            - sum(debt["balance_vnd"] for debt in body["debts"])
        )
        assert body["assessment"]["net_worth_vnd"] == expected, profile_id


def test_a_debt_payment_fits_inside_the_ledger_category_that_records_it(api):
    """The ledger is the actual outflow, so a loan payment named in it must not exceed its row."""
    client, url = api
    engine = create_engine(url)
    for profile_id in PROFILES:
        headers, created = _session(client, profile_id)
        debts = client.get("/profile/context", headers=headers).json()["debts"]
        for debt in debts:
            category = debt["recorded_in_ledger_category"]
            assert category is not None, (profile_id, debt["label"])
            with engine.connect() as connection:
                month_total = connection.execute(
                    select(func.sum(ledger_transactions.c.amount_vnd)).where(
                        ledger_transactions.c.session_id == created["session_id"],
                        ledger_transactions.c.category == category,
                        ledger_transactions.c.direction == "expense",
                        ledger_transactions.c.transaction_date >= "2026-10-01",
                        ledger_transactions.c.transaction_date <= "2026-10-31",
                    )
                ).scalar_one()
            assert debt["monthly_payment_vnd"] <= month_total, (profile_id, debt["label"])


def test_every_income_and_expense_row_has_a_counterparty_and_no_alias_looks_like_an_account(api):
    client, url = api
    engine = create_engine(url)
    for profile_id in PROFILES:
        _, created = _session(client, profile_id)
        with engine.connect() as connection:
            total = connection.execute(
                select(func.count()).where(ledger_transactions.c.session_id == created["session_id"])
            ).scalar_one()
            linked = connection.execute(
                select(func.count())
                .select_from(
                    ledger_transactions.join(
                        ledger_transaction_counterparties,
                        ledger_transaction_counterparties.c.transaction_id == ledger_transactions.c.id,
                    )
                )
                .where(ledger_transactions.c.session_id == created["session_id"])
            ).scalar_one()
            aliases = connection.execute(
                select(ledger_counterparties.c.alias).where(
                    ledger_counterparties.c.session_id == created["session_id"]
                )
            ).scalars().all()
        assert linked == total, profile_id
        assert aliases and not any(re.search(r"[0-9]{6,}|@", alias) for alias in aliases)


def test_own_account_transfers_and_refunds_are_not_linked_to_a_counterparty(api):
    client, url = api
    engine = create_engine(url)
    _, created = _session(client, "standard", ledger_variant="expanded")

    with engine.connect() as connection:
        rows = connection.execute(
            select(
                ledger_extended_transaction_semantics.c.transaction_type,
                ledger_transaction_counterparties.c.transaction_id,
            )
            .select_from(
                ledger_transactions.join(
                    ledger_extended_transaction_semantics,
                    ledger_extended_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
                ).outerjoin(
                    ledger_transaction_counterparties,
                    ledger_transaction_counterparties.c.transaction_id == ledger_transactions.c.id,
                )
            )
            .where(ledger_transactions.c.session_id == created["session_id"])
        ).all()
    types = {row.transaction_type for row in rows}
    assert {"internal_transfer", "refund"} <= types  # the expanded ledger really has them
    for row in rows:
        if row.transaction_type in {"internal_transfer", "refund"}:
            assert row.transaction_id is None, row.transaction_type


def test_top_counterparties_are_sorted_and_shares_are_bounded(api):
    client, url = api
    engine = create_engine(url)
    headers, created = _session(client, "variable_income")
    body = client.get("/profile/context", headers=headers).json()

    top = body["top_counterparties"]

    amounts = [item["amount_vnd"] for item in top]
    assert amounts == sorted(amounts, reverse=True)
    assert sum(item["share_of_outflow_bp"] for item in top) <= 10_000
    with engine.connect() as connection:
        from datetime import date

        wider = top_counterparties(
            connection, created["session_id"], date(2025, 11, 1), date(2026, 10, 31), limit=3
        )
    assert len(wider) == 3


def test_profile_context_survives_a_confirmed_profile_edit(api):
    client, _ = api
    headers, _ = _session(client, "standard")
    profile = client.get("/profile", headers=headers).json()
    draft = client.post(
        "/profile/drafts",
        headers=headers,
        json={
            "balance_vnd": profile["balance_vnd"] + 1_000_000,
            "reserve_vnd": profile["reserve_vnd"],
            "as_of": profile["as_of"],
            "items": profile["items"],
            "goals": profile["goals"],
            "base_snapshot_id": profile["snapshot_id"],
            "base_version": profile["version"],
        },
    )
    assert draft.status_code == 200, draft.text
    confirmed = client.post(
        f"/profile/drafts/{draft.json()['draft_id']}/confirm",
        headers={**headers, "Idempotency-Key": str(uuid4())},
    )
    assert confirmed.status_code == 200, confirmed.text

    after = client.get("/profile/context", headers=headers)

    assert after.status_code == 200
    assert after.json()["snapshot_id"] != profile["snapshot_id"]
    assert after.json()["household"]["living_arrangement"] == "alone"


def test_metadata_declares_the_context_tables():
    assert {
        "profile_context", "profile_debts", "profile_assets", "profile_insurance",
        "profile_annual_obligations", "profile_life_events", "ledger_counterparties",
        "ledger_transaction_counterparties",
    } <= set(metadata.tables)


# ---- pure assessment rules -------------------------------------------------------------

HOUSEHOLD = {
    "adults_with_income": 1, "dependent_children": 0, "dependent_parents": 0,
    "living_arrangement": "alone", "income_type": "salary", "income_stability": "stable",
    "income_sources": 1,
}


def _assess(**overrides):
    values = {
        "balance_vnd": 50_000_000, "reserve_vnd": 60_000_000, "declared_income_vnd": 20_000_000,
        "declared_expense_vnd": 10_000_000, "actual_income_vnd": 20_000_000,
        "actual_expense_vnd": 10_000_000, "household": dict(HOUSEHOLD), "debts": [], "assets": [],
        "insurance": [{"kind": "health", "label": "BHYT", "annual_premium_vnd": 1}],
    }
    values.update(overrides)
    return assess_profile(AssessmentInput(**values))


def _codes(result):
    return {(risk["code"], risk["severity"]) for risk in result["risks"]}


def test_reserve_target_grows_with_dependents_and_unstable_income_and_is_capped():
    assert reserve_target_months(HOUSEHOLD) == 3
    assert reserve_target_months({**HOUSEHOLD, "dependent_children": 1}) == 6
    assert reserve_target_months({**HOUSEHOLD, "income_stability": "variable"}) == 6
    assert reserve_target_months({**HOUSEHOLD, "dependent_parents": 2, "income_stability": "irregular"}) == 9


def test_a_healthy_profile_has_no_risks():
    result = _assess()

    assert result["risks"] == []
    assert result["reserve_gap_vnd"] == 0
    assert result["reserve_target_vnd"] == 30_000_000


def test_debt_service_thresholds_and_high_interest_debt():
    loan = {"kind": "personal_loan", "label": "x", "balance_vnd": 10, "monthly_payment_vnd": 6_000_000, "annual_rate_bp": 900}
    medium = _assess(debts=[{**loan, "monthly_payment_vnd": 6_000_000}])
    high = _assess(debts=[{**loan, "monthly_payment_vnd": 8_000_000}])
    card = _assess(debts=[{**loan, "monthly_payment_vnd": 100, "annual_rate_bp": 2800}])

    assert ("high_debt_service", "medium") in _codes(medium)
    assert ("high_debt_service", "high") in _codes(high)
    assert ("high_interest_debt", "high") in _codes(card)
    assert medium["debt_service_ratio_bp"] == 3_000


def test_reserve_below_one_month_of_expense_is_high_and_below_target_is_medium():
    medium = _assess(reserve_vnd=20_000_000)
    high = _assess(reserve_vnd=5_000_000)

    assert ("reserve_below_target", "medium") in _codes(medium)
    assert ("reserve_below_target", "high") in _codes(high)
    assert high["reserve_gap_vnd"] == 25_000_000


def test_missing_health_cover_and_dependents_without_life_cover_are_flagged():
    result = _assess(
        insurance=[],
        household={**HOUSEHOLD, "dependent_children": 1, "income_stability": "irregular"},
        reserve_vnd=500_000_000,
    )

    assert {("no_health_insurance", "high"), ("dependents_without_life_insurance", "medium"),
            ("irregular_income", "medium")} <= _codes(result)
    assert [risk["severity"] for risk in result["risks"]] == sorted(
        (risk["severity"] for risk in result["risks"]), key={"high": 0, "medium": 1, "low": 2}.get
    )


def test_zero_income_and_zero_expense_do_not_divide_by_zero():
    result = _assess(
        declared_income_vnd=0, declared_expense_vnd=0, actual_income_vnd=None, actual_expense_vnd=None
    )

    assert result["debt_service_ratio_bp"] is None
    assert result["reserve_months_covered"] is None
    assert {"no_ledger_history", "no_recurring_items"} <= set(result["data_gaps"])


def test_assets_split_into_liquid_and_total():
    result = _assess(
        assets=[
            {"kind": "savings_deposit", "label": "a", "value_vnd": 30_000_000, "liquidity": "locked"},
            {"kind": "gold", "label": "b", "value_vnd": 10_000_000, "liquidity": "days"},
        ]
    )

    assert result["total_assets_vnd"] == 90_000_000
    assert result["liquid_assets_vnd"] == 60_000_000
