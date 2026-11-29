"""Business-level checks for the synthetic demo profile ledger."""

import calendar
import hashlib
import runpy
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.db_schema import (
    LEDGER_INCOME_CATEGORY_TYPES,
    canonical_transaction_type_expression,
    demo_datasets,
    financial_snapshots,
    ledger_accounts,
    ledger_extended_transaction_semantics,
    ledger_receivable_collections,
    ledger_receivables,
    ledger_refund_links,
    ledger_transaction_accounts,
    ledger_transaction_semantics,
    ledger_transactions,
    ledger_transfer_pairs,
    metadata,
    sessions,
)
from fintwin.seed import (
    UnsupportedTransactionType,
    cash_movement_vnd,
    infer_legacy_transaction_type,
    seed_demo_session,
    spending_vnd,
)
from sqlalchemy import create_engine, inspect, select

PROFILE_IDS = {"standard", "steady_salary", "variable_income", "tight_budget"}
PROFILE_TRANSACTION_COUNTS = {
    "standard": 1440,
    "steady_salary": 1467,
    "variable_income": 1475,
    "tight_budget": 1456,
}
LEDGER_CATEGORIES = {
    "salary",
    "freelance",
    "allowance",
    "housing",
    "food",
    "utilities",
    "transport",
    "family_support",
    "education",
    "lifestyle",
    "medical",
    "shopping",
}


def _db_url(tmp_path, name="mock-ledger.db"):
    return f"sqlite+pysqlite:///{tmp_path / name}"


def _client(tmp_path, name="mock-ledger.db"):
    return TestClient(create_app(_db_url(tmp_path, name)))


def _headers(session_body):
    return {"Authorization": f"Bearer {session_body['token']}"}


def _month_keys(start: date, count: int) -> list[str]:
    keys = []
    for offset in range(count):
        month_index = start.year * 12 + start.month - 1 + offset
        month = date(month_index // 12, month_index % 12 + 1, 1)
        keys.append(month.strftime("%Y-%m"))
    return keys


def _transaction_facts(transactions):
    """Drop session-specific ordering while retaining every public ledger fact."""
    return sorted(
        (
            transaction["transaction_date"],
            transaction["direction"],
            transaction["amount_vnd"],
            transaction["category"],
            transaction["label"],
        )
        for transaction in transactions
    )


def _assert_valid_year(history, session_body, profile):
    dataset = history["dataset"]
    transactions = history["transactions"]
    monthly = history["monthly"]

    assert dataset["basis"] == session_body["basis"] == "synthetic"
    assert dataset["profile_id"] == session_body["profile_id"]
    assert dataset["seed_version"] == "demo-ledger-v2"
    assert dataset["transaction_count"] == PROFILE_TRANSACTION_COUNTS[dataset["profile_id"]]
    assert dataset["seed_snapshot_id"] == session_body["snapshot_id"] == profile["snapshot_id"]
    assert dataset["seed_snapshot_balance_vnd"] == profile["balance_vnd"]
    assert dataset["as_of"] == profile["as_of"]

    start = date.fromisoformat(dataset["history_start"])
    end = date.fromisoformat(dataset["history_end"])
    as_of = date.fromisoformat(dataset["as_of"])
    assert start.day == 1
    assert end == as_of.replace(day=1) - timedelta(days=1)
    assert end.day == calendar.monthrange(end.year, end.month)[1]
    expected_months = _month_keys(start, 12)
    assert monthly and [item["month"] for item in monthly] == expected_months
    assert expected_months[-1] == end.strftime("%Y-%m")

    assert type(dataset["opening_balance_vnd"]) is int
    assert dataset["opening_balance_vnd"] >= 0
    assert type(dataset["transaction_count"]) is int
    assert dataset["transaction_count"] == len(transactions) > 0

    per_month = {
        month: {"income_vnd": 0, "expense_vnd": 0, "net_cashflow_vnd": 0}
        for month in expected_months
    }
    income_total = 0
    expense_total = 0
    parsed_dates = []
    for transaction in transactions:
        assert set(transaction) == {
            "transaction_date",
            "direction",
            "amount_vnd",
            "category",
            "label",
        }
        transaction_date = date.fromisoformat(transaction["transaction_date"])
        parsed_dates.append(transaction_date)
        assert start <= transaction_date <= end
        assert transaction["direction"] in {"income", "expense"}
        assert transaction["category"] in LEDGER_CATEGORIES
        assert isinstance(transaction["label"], str) and transaction["label"]
        assert type(transaction["amount_vnd"]) is int
        assert transaction["amount_vnd"] > 0

        month = transaction_date.strftime("%Y-%m")
        amount = transaction["amount_vnd"]
        if transaction["direction"] == "income":
            per_month[month]["income_vnd"] += amount
            per_month[month]["net_cashflow_vnd"] += amount
            income_total += amount
        else:
            per_month[month]["expense_vnd"] += amount
            per_month[month]["net_cashflow_vnd"] -= amount
            expense_total += amount

    assert parsed_dates == sorted(parsed_dates)
    assert income_total > 0 and expense_total > 0

    running_balance = dataset["opening_balance_vnd"]
    for month_result in monthly:
        month = month_result["month"]
        for field in ("income_vnd", "expense_vnd", "net_cashflow_vnd", "closing_balance_vnd"):
            assert type(month_result[field]) is int
        assert month_result["income_vnd"] >= 0
        assert month_result["expense_vnd"] >= 0
        assert month_result["income_vnd"] == per_month[month]["income_vnd"]
        assert month_result["expense_vnd"] == per_month[month]["expense_vnd"]
        assert month_result["net_cashflow_vnd"] == per_month[month]["net_cashflow_vnd"]
        running_balance += month_result["net_cashflow_vnd"]
        assert month_result["closing_balance_vnd"] == running_balance

    assert type(dataset["seed_snapshot_balance_vnd"]) is int
    assert dataset["opening_balance_vnd"] + income_total - expense_total == (
        dataset["seed_snapshot_balance_vnd"]
    )
    assert monthly[-1]["closing_balance_vnd"] == dataset["seed_snapshot_balance_vnd"]
    assert dataset["reconciles_to_seed_snapshot"] is True


def test_demo_profile_catalog_is_fixed_and_synthetic(tmp_path):
    api = _client(tmp_path)

    response = api.get("/demo/profiles")

    assert response.status_code == 200
    body = response.json()
    assert body["basis"] == "synthetic"
    profiles = body["profiles"]
    assert {item["profile_id"] for item in profiles} == PROFILE_IDS
    assert len(profiles) == len(PROFILE_IDS)
    for profile in profiles:
        assert set(profile) == {"profile_id", "label", "description", "basis"}
        assert profile["basis"] == "synthetic"
        assert profile["label"] and profile["description"]


def test_demo_session_defaults_to_standard_and_rejects_untrusted_profile_overrides(tmp_path):
    api = _client(tmp_path)

    default_session = api.post("/demo/session")
    assert default_session.status_code == 200
    assert default_session.json()["profile_id"] == "standard"

    unknown_profile = api.post("/demo/session", json={"profile_id": "premium"})
    assert unknown_profile.status_code == 422
    caller_supplied_balance = api.post(
        "/demo/session", json={"profile_id": "standard", "balance_vnd": 1}
    )
    assert caller_supplied_balance.status_code == 422


@pytest.mark.parametrize(
    "profile_id", ["standard", "steady_salary", "variable_income", "tight_budget"]
)
def test_each_demo_profile_has_a_deterministic_reconciled_year(profile_id, tmp_path):
    api = _client(tmp_path)

    first_response = api.post("/demo/session", json={"profile_id": profile_id})
    assert first_response.status_code == 200
    first_session = first_response.json()
    first_headers = _headers(first_session)
    first_profile = api.get("/profile", headers=first_headers).json()
    first_history_response = api.get("/ledger/history", headers=first_headers)
    assert first_history_response.status_code == 200
    first_history = first_history_response.json()
    _assert_valid_year(first_history, first_session, first_profile)

    # A fresh session gets the same mock financial facts, while its bearer and
    # session/snapshot identity remain isolated.
    second_response = api.post("/demo/session", json={"profile_id": profile_id})
    assert second_response.status_code == 200
    second_session = second_response.json()
    second_history_response = api.get("/ledger/history", headers=_headers(second_session))
    assert second_history_response.status_code == 200
    second_history = second_history_response.json()
    assert second_session["session_id"] != first_session["session_id"]
    assert second_session["snapshot_id"] != first_session["snapshot_id"]
    assert second_session["token"] != first_session["token"]
    assert second_history["monthly"] == first_history["monthly"]
    assert _transaction_facts(second_history["transactions"]) == _transaction_facts(
        first_history["transactions"]
    )


def test_ledger_history_requires_bearer_and_uses_only_authenticated_session(tmp_path):
    api = _client(tmp_path)
    first = api.post("/demo/session", json={"profile_id": "steady_salary"}).json()
    second = api.post("/demo/session", json={"profile_id": "tight_budget"}).json()

    assert api.get("/ledger/history").status_code == 401
    first_history = api.get(
        "/ledger/history",
        headers=_headers(first),
        params={"session_id": second["session_id"]},
    )
    second_history = api.get("/ledger/history", headers=_headers(second))

    assert first_history.status_code == second_history.status_code == 200
    assert first_history.json()["dataset"]["profile_id"] == "steady_salary"
    assert first_history.json()["dataset"]["seed_snapshot_id"] == first["snapshot_id"]
    assert second_history.json()["dataset"]["profile_id"] == "tight_budget"
    assert second_history.json()["dataset"]["seed_snapshot_id"] == second["snapshot_id"]


def test_authenticated_legacy_session_without_dataset_gets_not_found(tmp_path):
    url = _db_url(tmp_path)
    api = TestClient(create_app(url))
    token = "legacy-ledger-session-token"
    session_id = str(uuid4())
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            sessions.insert().values(
                id=session_id,
                token_hash=hashlib.sha256(token.encode()).hexdigest(),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
    engine.dispose()

    response = api.get("/ledger/history", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 404


def test_reseeding_a_profile_does_not_duplicate_or_rewrite_ledger(tmp_path):
    engine = create_engine(_db_url(tmp_path))
    metadata.create_all(engine)
    session_id, snapshot_id = str(uuid4()), str(uuid4())
    seed_time = datetime(2026, 11, 28, tzinfo=UTC)

    with engine.begin() as connection:
        first = seed_demo_session(
            connection,
            session_id=session_id,
            snapshot_id=snapshot_id,
            profile_id="variable_income",
            now=seed_time,
        )
    with engine.connect() as connection:
        dataset_before = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == session_id)
        ).one()
        ledger_before = connection.execute(
            select(ledger_transactions)
            .where(ledger_transactions.c.session_id == session_id)
            .order_by(ledger_transactions.c.row_key)
        ).all()

    with engine.begin() as connection:
        second = seed_demo_session(
            connection,
            session_id=session_id,
            snapshot_id=snapshot_id,
            profile_id="variable_income",
            now=seed_time + timedelta(days=1),
        )
    with engine.connect() as connection:
        dataset_after = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == session_id)
        ).one()
        ledger_after = connection.execute(
            select(ledger_transactions)
            .where(ledger_transactions.c.session_id == session_id)
            .order_by(ledger_transactions.c.row_key)
        ).all()
    engine.dispose()

    assert second.session_id == first.session_id
    assert second.snapshot_id == first.snapshot_id
    assert second.profile_id == first.profile_id == "variable_income"
    assert second.transaction_count == first.transaction_count == len(ledger_before)
    assert dataset_after == dataset_before
    assert ledger_after == ledger_before


def test_seeded_canonical_types_separate_cash_movement_from_spending(tmp_path):
    engine = create_engine(_db_url(tmp_path))
    metadata.create_all(engine)
    session_id, snapshot_id = str(uuid4()), str(uuid4())

    with engine.begin() as connection:
        seed = seed_demo_session(
            connection,
            session_id=session_id,
            snapshot_id=snapshot_id,
            profile_id="steady_salary",
        )

    with engine.connect() as connection:
        rows = connection.execute(
            select(
                ledger_transactions.c.direction,
                ledger_transactions.c.amount_vnd,
                ledger_transactions.c.category,
                ledger_transaction_semantics.c.transaction_type,
                canonical_transaction_type_expression().label("canonical_type"),
            )
            .select_from(
                ledger_transactions.outerjoin(
                    ledger_transaction_semantics,
                    ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
                ).outerjoin(
                    ledger_extended_transaction_semantics,
                    ledger_extended_transaction_semantics.c.transaction_id
                    == ledger_transactions.c.id,
                )
            )
            .where(ledger_transactions.c.session_id == session_id)
        ).all()
        dataset = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == session_id)
        ).one()
        snapshot = connection.execute(
            select(financial_snapshots).where(financial_snapshots.c.id == snapshot_id)
        ).one()

    assert len(rows) == seed.transaction_count == dataset.transaction_count
    assert len(rows) == PROFILE_TRANSACTION_COUNTS["steady_salary"]
    assert all(row.transaction_type == row.canonical_type for row in rows)
    assert all(
        row.canonical_type == infer_legacy_transaction_type(row.direction, row.category)
        for row in rows
    )
    cash_movement = sum(
        cash_movement_vnd(row.direction, row.amount_vnd, row.canonical_type) for row in rows
    )
    spending = sum(
        spending_vnd(row.canonical_type, row.direction, row.amount_vnd) for row in rows
    )
    assert dataset.opening_balance_vnd + cash_movement == snapshot.balance_vnd
    assert spending == sum(row.amount_vnd for row in rows if row.direction == "expense")
    assert sum(
        spending_vnd(row.canonical_type, row.direction, row.amount_vnd)
        for row in rows
        if row.direction == "income"
    ) == 0
    engine.dispose()


def test_simple_cash_movement_and_spending_semantics():
    assert cash_movement_vnd("income", 1_250, "salary_income") == 1_250
    assert cash_movement_vnd("expense", 500, "expense") == -500
    assert spending_vnd("salary_income", "income", 1_250) == 0
    assert spending_vnd("expense", "expense", 500) == 500
    assert infer_legacy_transaction_type("income", "freelance") == "freelance_income"
    assert infer_legacy_transaction_type("expense", "housing") == "expense"
    assert {
        category: infer_legacy_transaction_type("income", category)
        for category in LEDGER_INCOME_CATEGORY_TYPES
    } == LEDGER_INCOME_CATEGORY_TYPES
    with pytest.raises(UnsupportedTransactionType, match="cannot infer"):
        infer_legacy_transaction_type("income", "housing")

    # A receivable collection is cash inflow without consumption spending.
    assert cash_movement_vnd("income", 500, "receivable") == 500
    assert spending_vnd("receivable", "income", 500) == 0
    with pytest.raises(UnsupportedTransactionType, match="unknown transaction type"):
        spending_vnd("not_a_real_type", "income", 500)


def test_expanded_transaction_types_have_defined_cash_and_spending_semantics():
    """L2.2 slice: internal_transfer/refund/debt_principal_repayment/
    paid_on_behalf now have defined `cash_movement_vnd`/`spending_vnd`
    semantics instead of raising -- see their row in
    `docs/api-contract.md` ("Bốn loại nghiệp vụ hẹp bổ sung")."""
    # internal_transfer: either direction is valid cash movement; never
    # counted as consumption spending.
    assert cash_movement_vnd("expense", 500, "internal_transfer") == -500
    assert cash_movement_vnd("income", 500, "internal_transfer") == 500
    assert spending_vnd("internal_transfer", "expense", 500) == 0
    assert spending_vnd("internal_transfer", "income", 500) == 0

    # refund: income-direction only; nets against expense (negative
    # spending), matching semantic/registry.py's actual_expense netting.
    assert cash_movement_vnd("income", 500, "refund") == 500
    assert spending_vnd("refund", "income", 500) == -500
    with pytest.raises(ValueError, match="requires income direction"):
        cash_movement_vnd("expense", 500, "refund")

    # debt_principal_repayment / paid_on_behalf: expense-direction only;
    # never counted as consumption spending.
    assert cash_movement_vnd("expense", 2_000_000, "debt_principal_repayment") == -2_000_000
    assert spending_vnd("debt_principal_repayment", "expense", 2_000_000) == 0
    assert cash_movement_vnd("expense", 300_000, "paid_on_behalf") == -300_000
    assert spending_vnd("paid_on_behalf", "expense", 300_000) == 0


def _legacy_v2_schema(engine):
    additive_l22_tables = {
        ledger_extended_transaction_semantics.name,
        ledger_accounts.name,
        ledger_transaction_accounts.name,
        ledger_transfer_pairs.name,
        ledger_receivables.name,
        ledger_receivable_collections.name,
        ledger_refund_links.name,
    }
    tables = [
        table
        for table in metadata.sorted_tables
        if table.name != ledger_transaction_semantics.name
        and table.name not in additive_l22_tables
    ]
    metadata.create_all(engine, tables=tables)


def _insert_legacy_v2_ledger(connection):
    session_id, snapshot_id, dataset_id = str(uuid4()), str(uuid4()), str(uuid4())
    token = "legacy-v2-ledger-token"
    now = datetime(2026, 11, 28, tzinfo=UTC)
    connection.execute(
        sessions.insert().values(
            id=session_id,
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            expires_at=now + timedelta(hours=1),
        )
    )
    connection.execute(
        financial_snapshots.insert().values(
            id=snapshot_id,
            session_id=session_id,
            version=1,
            as_of_date=date(2026, 11, 28),
            balance_vnd=1_175,
            reserve_vnd=200,
        )
    )
    connection.execute(
        demo_datasets.insert().values(
            id=dataset_id,
            session_id=session_id,
            snapshot_id=snapshot_id,
            profile_key="standard",
            seed_version="demo-ledger-v2",
            basis="synthetic",
            as_of_date=date(2026, 11, 28),
            history_start=date(2025, 11, 1),
            history_end=date(2026, 10, 31),
            opening_balance_vnd=1_000,
            transaction_count=2,
        )
    )
    ledger_rows = [
        {
            "id": str(uuid4()),
            "session_id": session_id,
            "dataset_id": dataset_id,
            "row_key": "2026-01-05:income:salary:0",
            "transaction_date": date(2026, 1, 5),
            "direction": "income",
            "amount_vnd": 200,
            "category": "salary",
            "label": "Salary",
        },
        {
            "id": str(uuid4()),
            "session_id": session_id,
            "dataset_id": dataset_id,
            "row_key": "2026-01-06:expense:housing:0",
            "transaction_date": date(2026, 1, 6),
            "direction": "expense",
            "amount_vnd": 25,
            "category": "housing",
            "label": "Housing",
        },
    ]
    connection.execute(ledger_transactions.insert(), ledger_rows)
    return session_id, ledger_rows


def _read_canonical_types(connection, session_id):
    return connection.execute(
        select(
            ledger_transactions.c.id,
            canonical_transaction_type_expression().label("canonical_type"),
        )
        .select_from(
            ledger_transactions.outerjoin(
                ledger_transaction_semantics,
                ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
            ).outerjoin(
                ledger_extended_transaction_semantics,
                ledger_extended_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
            )
        )
        .where(ledger_transactions.c.session_id == session_id)
        .order_by(ledger_transactions.c.row_key)
    ).all()


def test_existing_sqlite_v2_volume_gets_additive_sidecar_and_fallback(tmp_path):
    url = _db_url(tmp_path, "existing-v2.db")
    engine = create_engine(url)
    _legacy_v2_schema(engine)
    with engine.begin() as connection:
        session_id, legacy_rows = _insert_legacy_v2_ledger(connection)
    assert ledger_transaction_semantics.name not in inspect(engine).get_table_names()
    engine.dispose()

    create_app(url)  # Startup creates only the missing additive table.

    engine = create_engine(url)
    assert ledger_transaction_semantics.name in inspect(engine).get_table_names()
    assert {
        ledger_extended_transaction_semantics.name,
        ledger_accounts.name,
        ledger_transaction_accounts.name,
        ledger_transfer_pairs.name,
        ledger_receivables.name,
        ledger_receivable_collections.name,
        ledger_refund_links.name,
    } <= set(inspect(engine).get_table_names())
    with engine.connect() as connection:
        rows = _read_canonical_types(connection, session_id)
        source_rows = connection.execute(
            select(ledger_transactions).where(ledger_transactions.c.session_id == session_id)
        ).all()
        sidecar_rows = connection.execute(
            select(ledger_transaction_semantics.c.transaction_id)
        ).all()
    assert len(source_rows) == len(legacy_rows) == 2
    assert sidecar_rows == []
    assert [row.canonical_type for row in rows] == ["salary_income", "expense"]
    engine.dispose()


def test_alembic_0003_migration_adds_sidecar_without_rewriting_v2_rows(tmp_path):
    engine = create_engine(_db_url(tmp_path, "migration-v2.db"))
    _legacy_v2_schema(engine)
    with engine.begin() as connection:
        session_id, legacy_rows = _insert_legacy_v2_ledger(connection)

    migration_path = (
        Path(__file__).parents[1]
        / "db"
        / "migrations"
        / "versions"
        / "0003_ledger_transaction_semantics.py"
    )
    upgrade = runpy.run_path(str(migration_path))["upgrade"]
    with engine.begin() as connection, Operations.context(
        MigrationContext.configure(connection)
    ):
        upgrade()

    metadata.create_all(engine, tables=[ledger_extended_transaction_semantics])

    with engine.connect() as connection:
        rows = _read_canonical_types(connection, session_id)
        source_rows = connection.execute(
            select(ledger_transactions).where(ledger_transactions.c.session_id == session_id)
        ).all()
    assert len(source_rows) == len(legacy_rows) == 2
    assert [row.canonical_type for row in rows] == ["salary_income", "expense"]
    assert ledger_transaction_semantics.name in inspect(engine).get_table_names()
    engine.dispose()
