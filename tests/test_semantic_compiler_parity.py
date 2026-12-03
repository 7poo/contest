"""Parity: the semantic compiler must equal the legacy registry (`query_metric`) number for number.

The registry stays the reference implementation for the HTTP endpoints. The compiler may only back
the agent tool because every metric x grouping the registry supports gives identical values, keys,
order and zero-fill on all four demo profiles, on the expanded ledger (refunds, transfers, paid on
behalf, receivables), after a confirmed reconciliation and after a confirmed bill split.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.db_schema import (
    demo_datasets,
    ledger_accounts,
    ledger_extended_transaction_semantics,
    ledger_transaction_accounts,
    ledger_transaction_semantics,
    ledger_transactions,
)
from fintwin.semantic.compiler import StructuredQuery, build_scope, execute
from fintwin.semantic.registry import query_metric
from sqlalchemy import create_engine, insert, select

PROFILES = ("standard", "steady_salary", "variable_income", "tight_budget")
VARIANTS = ("classic", "expanded")
SCALAR_METRICS = ("total_income", "actual_expense", "cash_outflow", "net_cashflow", "savings_rate")
# The groupings the registry supports (registry._validate_request).
REGISTRY_GROUPINGS = {
    "actual_expense": ("date", "category", "month"),
    "total_income": ("month",),
    "net_cashflow": ("month",),
}


class Harness:
    def __init__(self, tmp_path, name="parity.db"):
        self.url = f"sqlite+pysqlite:///{tmp_path / name}"
        self.api = TestClient(create_app(self.url))
        self.engine = create_engine(self.url)

    def create(self, profile_id, variant="classic"):
        body = self.api.post("/demo/session", json={"profile_id": profile_id, "ledger_variant": variant}).json()
        headers = {"Authorization": f"Bearer {body['token']}"}
        return body["session_id"], headers

    def snapshot_id(self, headers):
        return self.api.get("/profile", headers=headers).json()["snapshot_id"]

    def dataset(self, session_id):
        with self.engine.connect() as connection:
            return connection.execute(
                select(demo_datasets.c.history_start, demo_datasets.c.history_end).where(
                    demo_datasets.c.session_id == session_id
                )
            ).one()

    def periods(self, session_id):
        dataset = self.dataset(session_id)
        end = dataset.history_end
        first_of_end_month = end.replace(day=1)
        index = end.year * 12 + end.month - 1 - 2
        three_months_start = date(index // 12, index % 12 + 1, 1)
        index24 = end.year * 12 + end.month - 1 - 23
        window_start = max(dataset.history_start, date(index24 // 12, index24 % 12 + 1, 1))
        previous_end = first_of_end_month - timedelta(days=1)
        mid_start = max(dataset.history_start, end - timedelta(days=45))
        return {
            "full_window": (window_start, end),
            "three_months": (max(three_months_start, dataset.history_start), end),
            "last_partial_month": (first_of_end_month, end),
            "previous_full_month": (previous_end.replace(day=1), previous_end),
            "mid_month_range": (mid_start, mid_start + timedelta(days=20)),
            "single_day": (end, end),
        }

    def registry(self, session_id, metric, period, group_by=None, category=None):
        with self.engine.connect() as connection:
            return query_metric(
                connection,
                session_id,
                metric,
                {"category": category} if category else {},
                f"{period[0].isoformat()}:{period[1].isoformat()}",
                source="ledger",
                metric_version="v2",
                group_by=group_by,
            )

    def compiler(self, session_id, snapshot_id, **query):
        with self.engine.connect() as connection:
            scope = build_scope(connection, session_id=session_id, snapshot_id=snapshot_id)
            return execute(StructuredQuery.model_validate(query), scope, connection)


def _range(period):
    return {"start_date": period[0].isoformat(), "end_date": period[1].isoformat()}


def _same_value(compiled, registry):
    if registry is None or compiled is None:
        assert compiled is registry
    elif isinstance(compiled, Decimal):
        assert float(compiled) == registry  # exactly the registry's float
    else:
        assert type(compiled) is int and compiled == registry


def assert_parity(harness: Harness, session_id: str, snapshot_id: str) -> int:
    """Compare every registry-supported (metric, grouping, period, filter) cell; return cell count."""
    cells = 0
    for period in harness.periods(session_id).values():
        for metric in SCALAR_METRICS:
            expected = harness.registry(session_id, metric, period)
            got = harness.compiler(session_id, snapshot_id, metrics=[metric], time_range=_range(period))
            assert len(got.rows) == 1 and got.rows[0].group == {}
            _same_value(got.rows[0].value, expected.value)
            cells += 1
        for category in (None, "food", "housing", "shopping"):
            for group_by in REGISTRY_GROUPINGS["actual_expense"]:
                expected = harness.registry(session_id, "actual_expense", period, group_by, category)
                filters = {"category": [category]} if category else {}
                got = harness.compiler(
                    session_id,
                    snapshot_id,
                    metrics=["actual_expense"],
                    dimensions=[group_by],
                    filters=filters,
                    time_range=_range(period),
                )
                assert [(row.group[group_by], row.value) for row in got.rows] == [
                    (group.key, group.value) for group in expected.groups
                ]
                assert sum(row.value for row in got.rows) == expected.value
                cells += 1
            if category:
                expected = harness.registry(session_id, "actual_expense", period, None, category)
                got = harness.compiler(
                    session_id,
                    snapshot_id,
                    metrics=["actual_expense"],
                    filters={"category": [category]},
                    time_range=_range(period),
                )
                _same_value(got.rows[0].value, expected.value)
                cells += 1
        for metric in ("total_income", "net_cashflow"):
            expected = harness.registry(session_id, metric, period, "month")
            got = harness.compiler(
                session_id, snapshot_id, metrics=[metric], dimensions=["month"], time_range=_range(period)
            )
            assert [(row.group["month"], row.value) for row in got.rows] == [
                (group.key, group.value) for group in expected.groups
            ]
            cells += 1
        # Ranking and limit match the registry's groups ordered by (-value, key).
        for metric, group_by in (("actual_expense", "category"), ("actual_expense", "month"), ("net_cashflow", "month")):
            groups = harness.registry(session_id, metric, period, group_by).groups
            ranked = sorted(groups, key=lambda group: (-group.value, group.key))[:3]
            got = harness.compiler(
                session_id,
                snapshot_id,
                metrics=[metric],
                dimensions=[group_by],
                time_range=_range(period),
                order_by={"metric": metric, "direction": "desc"},
                limit=3,
            )
            assert [(row.group[group_by], row.value) for row in got.rows] == [
                (group.key, group.value) for group in ranked
            ]
            cells += 1
    return cells


def assert_extra_groupings_consistent(harness: Harness, session_id: str, snapshot_id: str) -> None:
    """Groupings the registry lacks must still add up to the registry's scalar."""
    period = harness.periods(session_id)["full_window"]
    for metric in ("total_income", "actual_expense", "cash_outflow", "net_cashflow"):
        scalar = harness.registry(session_id, metric, period).value
        for dimensions in (["category"], ["date"], ["transaction_type"], ["month", "category"]):
            got = harness.compiler(
                session_id, snapshot_id, metrics=[metric], dimensions=dimensions, time_range=_range(period)
            )
            assert sum(row.value for row in got.rows) == scalar, (metric, dimensions)
    # Month-by-month savings rate equals the registry's rate recomputed on each single month.
    monthly = harness.compiler(
        session_id, snapshot_id, metrics=["savings_rate"], dimensions=["month"], time_range=_range(period)
    )
    for row in monthly.rows:
        year, month = map(int, row.group["month"].split("-"))
        first = date(year, month, 1)
        last = date(year, month, monthrange(year, month)[1])
        expected = harness.registry(
            session_id, "savings_rate", (max(first, period[0]), min(last, period[1]))
        ).value
        _same_value(row.value, expected)


@pytest.mark.parametrize("profile_id", PROFILES)
@pytest.mark.parametrize("variant", VARIANTS)
def test_compiler_matches_registry_on_every_profile(tmp_path, profile_id, variant):
    harness = Harness(tmp_path)
    session_id, headers = harness.create(profile_id, variant)
    snapshot_id = harness.snapshot_id(headers)
    assert assert_parity(harness, session_id, snapshot_id) > 100
    assert_extra_groupings_consistent(harness, session_id, snapshot_id)


def test_expanded_ledger_actually_exercises_refunds_transfers_and_receivables(tmp_path):
    """Guard against a vacuous parity pass: the fixture must contain the tricky row types."""
    harness = Harness(tmp_path)
    session_id, headers = harness.create("standard", "expanded")
    snapshot_id = harness.snapshot_id(headers)
    period = harness.periods(session_id)["full_window"]
    got = harness.compiler(
        session_id, snapshot_id, metrics=["net_cashflow"], dimensions=["transaction_type"], time_range=_range(period)
    )
    seen = {row.group["transaction_type"] for row in got.rows}
    assert {"refund", "paid_on_behalf", "receivable"} <= seen, seen
    with harness.engine.connect() as connection:
        stored = set(
            connection.execute(select(ledger_extended_transaction_semantics.c.transaction_type).distinct()).scalars()
        )
    assert "internal_transfer" in stored  # excluded from net cash flow, so only visible in storage
    expense = harness.compiler(
        session_id, snapshot_id, metrics=["actual_expense"], dimensions=["transaction_type"], time_range=_range(period)
    )
    assert {row.group["transaction_type"]: row.value for row in expense.rows}["refund"] < 0
    outflow = harness.compiler(session_id, snapshot_id, metrics=["cash_outflow"], time_range=_range(period))
    spend = harness.compiler(session_id, snapshot_id, metrics=["actual_expense"], time_range=_range(period))
    assert outflow.rows[0].value > spend.rows[0].value  # principal and paid-on-behalf are outflow, not spend


def test_compiler_matches_registry_after_confirmed_reconciliation(tmp_path):
    harness = Harness(tmp_path)
    session_id, headers = harness.create("steady_salary", "expanded")
    snapshot_id = harness.snapshot_id(headers)
    history = harness.api.get("/ledger/history", headers=headers).json()
    profile = harness.api.get("/profile", headers=headers).json()
    day = history["dataset"]["history_end"]
    period = (date.fromisoformat(day), date.fromisoformat(day))
    before = harness.compiler(
        session_id, snapshot_id, metrics=["total_income", "actual_expense"], time_range=_range(period)
    )
    body = {
        "base_snapshot_id": profile["snapshot_id"],
        "base_version": profile["version"],
        "transaction_date": day,
        "entries": [
            {"entry_id": str(uuid4()), "direction": "income", "amount_vnd": 70_000, "category": "salary"},
            {"entry_id": str(uuid4()), "direction": "income", "amount_vnd": 5_000, "category": "freelance"},
            {"entry_id": str(uuid4()), "direction": "expense", "amount_vnd": 12_345, "category": "food"},
            {"entry_id": str(uuid4()), "direction": "expense", "amount_vnd": 9_999, "category": "shopping"},
        ],
    }
    draft = harness.api.post("/ledger/reconciliation/drafts", headers=headers, json=body)
    assert draft.status_code == 200, draft.text
    confirmed = harness.api.post(
        f"/ledger/reconciliation/drafts/{draft.json()['draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "parity-recon"},
    )
    assert confirmed.status_code == 200, confirmed.text
    snapshot_id = harness.snapshot_id(headers)

    after = harness.compiler(
        session_id, snapshot_id, metrics=["total_income", "actual_expense"], time_range=_range(period)
    )
    assert after.rows[0].value == before.rows[0].value + 75_000
    assert after.rows[1].value == before.rows[1].value + 22_344
    assert after.provenance["history_scope"] == "seed_plus_confirmed_reconciliation"
    assert before.provenance["history_scope"] == "seed_only"
    assert assert_parity(harness, session_id, snapshot_id) > 100
    assert_extra_groupings_consistent(harness, session_id, snapshot_id)


def _insert_source_expense(harness: Harness, session_id: str, *, amount_vnd=1_200_000) -> tuple[str, date]:
    transaction_id = str(uuid4())
    row_key = "parity-bill-source"
    with harness.engine.begin() as connection:
        dataset = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == session_id)
        ).mappings().one()
        account_id = connection.execute(
            select(ledger_accounts.c.id)
            .where(ledger_accounts.c.session_id == session_id, ledger_accounts.c.dataset_id == dataset["id"])
            .limit(1)
        ).scalar_one()
        when = dataset["history_end"] - timedelta(days=5)
        connection.execute(
            insert(ledger_transactions).values(
                id=transaction_id,
                session_id=session_id,
                dataset_id=dataset["id"],
                row_key=row_key,
                transaction_date=when,
                direction="expense",
                amount_vnd=amount_vnd,
                category="food",
                label="Parity bill fixture",
            )
        )
        connection.execute(
            insert(ledger_transaction_semantics).values(transaction_id=transaction_id, transaction_type="expense")
        )
        connection.execute(
            insert(ledger_transaction_accounts).values(
                row_key=row_key, session_id=session_id, dataset_id=dataset["id"], account_id=account_id
            )
        )
    return transaction_id, when


def test_compiler_matches_registry_after_confirmed_bill_split(tmp_path):
    harness = Harness(tmp_path)
    session_id, headers = harness.create("standard", "expanded")
    source_id, source_date = _insert_source_expense(harness, session_id)
    snapshot_id = harness.snapshot_id(headers)
    day = (source_date, source_date)
    before = harness.compiler(
        session_id, snapshot_id, metrics=["actual_expense", "cash_outflow"], time_range=_range(day)
    )
    profile = harness.api.get("/profile", headers=headers).json()
    body = {
        "source_transaction_id": source_id,
        "payer_participant_id": "payer",
        "participants": [{"participant_id": p} for p in ("payer", "a", "b", "c")],
        "items": [
            {"item_id": "food", "amount_vnd": 900_000, "owner_participant_ids": ["payer", "a", "b", "c"]},
            {"item_id": "drinks", "amount_vnd": 300_000, "owner_participant_ids": ["a", "b", "c"]},
        ],
        "base_snapshot_id": profile["snapshot_id"],
        "base_version": profile["version"],
    }
    draft = harness.api.post("/bills/drafts", headers=headers, json=body)
    assert draft.status_code == 200, draft.text
    confirmed = harness.api.post(
        f"/bills/drafts/{draft.json()['bill_draft_id']}/confirm",
        headers=headers | {"Idempotency-Key": "parity-bill"},
    )
    assert confirmed.status_code == 200, confirmed.text
    snapshot_id = harness.snapshot_id(headers)

    after = harness.compiler(
        session_id, snapshot_id, metrics=["actual_expense", "cash_outflow"], time_range=_range(day)
    )
    assert after.rows[0].value == before.rows[0].value - 975_000  # only the payer share stays
    assert after.rows[1].value == before.rows[1].value  # cash out is still the full bill
    assert assert_parity(harness, session_id, snapshot_id) > 100
    assert_extra_groupings_consistent(harness, session_id, snapshot_id)
