"""L2.2 paired transfers, refund links, receivables, and expanded seed checks."""

from datetime import date
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.db_schema import (
    demo_datasets,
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
)
from fintwin.ledger import (
    LedgerLinkError,
    link_refund,
    pair_internal_transfer,
    record_receivable_collection,
)
from fintwin.seed import seed_demo_session
from fintwin.semantic.registry import query_metric
from sqlalchemy import create_engine, delete, event, select
from sqlalchemy.exc import IntegrityError


def _setup(tmp_path, *, name="ledger-links.db"):
    url = f"sqlite+pysqlite:///{tmp_path / name}"
    client = TestClient(create_app(url))
    expanded = client.post("/demo/session", json={"ledger_variant": "expanded"}).json()
    classic = client.post("/demo/session").json()
    return url, client, expanded, classic


def _headers(session):
    return {"Authorization": f"Bearer {session['token']}"}


def test_expanded_variant_is_seeded_through_demo_session_and_reconciles(tmp_path):
    _, client, expanded, classic = _setup(tmp_path)
    expanded_history = client.get("/ledger/history", headers=_headers(expanded)).json()
    classic_history = client.get("/ledger/history", headers=_headers(classic)).json()

    assert expanded["ledger_variant"] == "expanded"
    assert classic["ledger_variant"] == "classic"
    assert expanded["profile_id"] == classic["profile_id"] == "standard"
    assert expanded_history["dataset"]["ledger_variant"] == "expanded"
    assert expanded_history["dataset"]["seed_version"] == "demo-ledger-expanded-v1"
    assert expanded_history["dataset"]["transaction_count"] == 1_447
    assert expanded_history["dataset"]["reconciles_to_seed_snapshot"] is True
    assert expanded_history["dataset"]["accounts_reconcile_to_seed_snapshot"] is True
    assert classic_history["dataset"]["transaction_count"] == 1_440
    assert classic_history["dataset"]["seed_version"] == "demo-ledger-v2"
    assert set(classic_history["transactions"][0]) == {
        "transaction_date",
        "direction",
        "amount_vnd",
        "category",
        "label",
    }

    october = next(item for item in expanded_history["monthly"] if item["month"] == "2026-10")
    assert october["income_vnd"] == 20_000_000
    assert october["expense_vnd"] == 18_000_000
    assert october["cash_inflow_vnd"] == 20_500_000
    assert october["cash_outflow_vnd"] == 18_500_000
    assert october["net_cashflow_vnd"] == 2_000_000
    assert october["cash_inflow_vnd"] - october["cash_outflow_vnd"] == october[
        "net_cashflow_vnd"
    ]

    transfers = expanded_history["transfers"]
    assert len(transfers) == 1
    transfer = transfers[0]
    assert type(transfer["amount_vnd"]) is int and transfer["amount_vnd"] == 1_000_000
    assert transfer["transaction_date"] == "2026-10-09"
    assert transfer["source_account_id"] != transfer["destination_account_id"]
    transfer_transactions = [
        item for item in expanded_history["transactions"] if item.get("transfer_code")
    ]
    assert len(transfer_transactions) == 2
    outgoing = next(item for item in transfer_transactions if item["direction"] == "expense")
    incoming = next(item for item in transfer_transactions if item["direction"] == "income")
    assert outgoing["transaction_id"] == transfer["outgoing_transaction_id"]
    assert incoming["transaction_id"] == transfer["incoming_transaction_id"]
    assert outgoing["paired_transaction_id"] == incoming["transaction_id"]
    assert incoming["paired_transaction_id"] == outgoing["transaction_id"]
    assert outgoing["account_id"] != incoming["account_id"]

    receivable = expanded_history["receivables"][0]
    assert type(receivable["amount_vnd"]) is int
    assert receivable["amount_vnd"] == receivable["collected_vnd"] == 300_000
    assert receivable["outstanding_vnd"] == 0
    assert [item["amount_vnd"] for item in receivable["collections"]] == [100_000, 200_000]
    origin_id = receivable["paid_on_behalf_transaction_id"]
    paid_row = next(
        item
        for item in expanded_history["transactions"]
        if item["transaction_id"] == origin_id
    )
    assert paid_row["transaction_type"] == "paid_on_behalf"
    assert paid_row["receivable_id"] == receivable["receivable_id"]
    collection_ids = {item["transaction_id"] for item in receivable["collections"]}
    collection_rows = [
        item
        for item in expanded_history["transactions"]
        if item["transaction_id"] in collection_ids
    ]
    assert len(collection_rows) == 2
    assert all(item["transaction_type"] == "receivable" for item in collection_rows)
    assert all(item["original_transaction_id"] == origin_id for item in collection_rows)

    refund_row = next(
        item
        for item in expanded_history["transactions"]
        if item["transaction_type"] == "refund"
    )
    original_expense = next(
        item
        for item in expanded_history["transactions"]
        if item["transaction_id"] == refund_row["original_transaction_id"]
    )
    assert original_expense["transaction_type"] == "expense"
    assert original_expense["category"] == refund_row["category"] == "shopping"
    assert refund_row["transaction_id"] in original_expense["refund_transaction_ids"]

    # Collections are cash movement but neither consumption nor savings income;
    # the paired transfer is absent from external net cashflow and gross metric inputs.
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'ledger-links.db'}")
    with engine.connect() as connection:
        net = query_metric(
            connection,
            expanded["session_id"],
            "net_cashflow",
            {},
            "2026-10-01:2026-10-31",
            source="ledger",
        )
        expense = query_metric(
            connection,
            expanded["session_id"],
            "actual_expense",
            {},
            "2026-10-01:2026-10-31",
            source="ledger",
        )
        savings = query_metric(
            connection,
            expanded["session_id"],
            "savings_rate",
            {},
            "2026-10-01:2026-10-31",
            source="ledger",
        )
    engine.dispose()
    assert net.value == 2_000_000
    assert expense.value == 18_000_000
    assert savings.value == pytest.approx(0.1)


def test_receivable_collection_partial_full_and_over_limit(tmp_path):
    url, client, expanded, _ = _setup(tmp_path, name="receivable-bounds.db")
    engine = create_engine(url)
    with engine.begin() as connection:
        dataset = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == expanded["session_id"])
        ).one()
        receivable = connection.execute(
            select(ledger_receivables).where(
                ledger_receivables.c.session_id == expanded["session_id"]
            )
        ).one()
        collection_rows = connection.execute(
            select(ledger_receivable_collections.c.row_key).where(
                ledger_receivable_collections.c.receivable_id == receivable.id
            )
        ).all()
        transactions = connection.execute(
            select(ledger_transactions.c.id, ledger_transactions.c.row_key).where(
                ledger_transactions.c.dataset_id == dataset.id,
                ledger_transactions.c.row_key.in_([row.row_key for row in collection_rows]),
            )
        ).all()
        transaction_id_by_row_key = {row.row_key: row.id for row in transactions}
        refund = connection.execute(
            select(ledger_refund_links).where(ledger_refund_links.c.dataset_id == dataset.id)
        ).one()
        refund_transactions = connection.execute(
            select(ledger_transactions.c.id, ledger_transactions.c.row_key).where(
                ledger_transactions.c.dataset_id == dataset.id,
                ledger_transactions.c.row_key.in_(
                    [refund.original_row_key, refund.refund_row_key]
                ),
            )
        ).all()
        refund_transaction_ids = {row.row_key: row.id for row in refund_transactions}
        other_category_expense_id = connection.execute(
            select(ledger_transactions.c.id)
            .where(
                ledger_transactions.c.dataset_id == dataset.id,
                ledger_transactions.c.direction == "expense",
                ledger_transactions.c.category == "food",
            )
            .limit(1)
        ).scalar_one()
        connection.execute(
            delete(ledger_receivable_collections).where(
                ledger_receivable_collections.c.receivable_id == receivable.id
            )
        )
        first_collection_row_key = collection_rows[0].row_key
        second_collection_row_key = collection_rows[1].row_key
        first_transaction_id = transaction_id_by_row_key[first_collection_row_key]
        second_transaction_id = transaction_id_by_row_key[second_collection_row_key]
        # The inserted helper creates the first partial link in this transaction.
        record_receivable_collection(
            connection,
            session_id=expanded["session_id"],
            dataset_id=dataset.id,
            receivable_id=receivable.id,
            transaction_id=first_transaction_id,
        )
        linked_after_first = connection.execute(
            select(ledger_receivable_collections.c.amount_vnd).where(
                ledger_receivable_collections.c.receivable_id == receivable.id
            )
        ).scalar_one()
        assert linked_after_first == 100_000
        with pytest.raises(LedgerLinkError, match="cumulative refunds"):
            link_refund(
                connection,
                session_id=expanded["session_id"],
                dataset_id=dataset.id,
                original_transaction_id=refund_transaction_ids[refund.original_row_key],
                refund_transaction_id=refund_transaction_ids[refund.refund_row_key],
            )
        with pytest.raises(LedgerLinkError, match="category must match"):
            link_refund(
                connection,
                session_id=expanded["session_id"],
                dataset_id=dataset.id,
                original_transaction_id=other_category_expense_id,
                refund_transaction_id=refund_transaction_ids[refund.refund_row_key],
            )

    partial = client.get("/ledger/history", headers=_headers(expanded)).json()["receivables"][0]
    assert partial["collected_vnd"] == 100_000
    assert partial["outstanding_vnd"] == 200_000

    with engine.begin() as connection:
        record_receivable_collection(
            connection,
            session_id=expanded["session_id"],
            dataset_id=dataset.id,
            receivable_id=receivable.id,
            transaction_id=second_transaction_id,
        )
        with pytest.raises(LedgerLinkError, match="cannot exceed"):
            record_receivable_collection(
                connection,
                session_id=expanded["session_id"],
                dataset_id=dataset.id,
                receivable_id=receivable.id,
                transaction_id=first_transaction_id,
            )
    full = client.get("/ledger/history", headers=_headers(expanded)).json()["receivables"][0]
    assert full["collected_vnd"] == full["amount_vnd"] == 300_000
    assert full["outstanding_vnd"] == 0
    engine.dispose()


def test_link_tables_reject_foreign_dataset_source_rows_at_database_boundary(tmp_path):
    url, client, first, _ = _setup(tmp_path, name="foreign-links.db")
    second = client.post("/demo/session", json={"ledger_variant": "expanded"}).json()
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    with engine.begin() as connection:
        first_dataset = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == first["session_id"])
        ).one()
        second_dataset = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == second["session_id"])
        ).one()
        first_accounts = connection.execute(
            select(ledger_accounts)
            .where(ledger_accounts.c.dataset_id == first_dataset.id)
            .order_by(ledger_accounts.c.account_key)
        ).all()
        receivable = connection.execute(
            select(ledger_receivables).where(ledger_receivables.c.dataset_id == first_dataset.id)
        ).one()
        existing_transfer = connection.execute(
            select(ledger_transfer_pairs).where(
                ledger_transfer_pairs.c.dataset_id == first_dataset.id
            )
        ).one()
        existing_refund = connection.execute(
            select(ledger_refund_links).where(ledger_refund_links.c.dataset_id == first_dataset.id)
        ).one()
        connection.execute(
            ledger_transactions.insert().values(
                id=str(uuid4()),
                session_id=second["session_id"],
                dataset_id=second_dataset.id,
                row_key="foreign-only-source-row",
                transaction_date=date(2026, 10, 1),
                direction="expense",
                amount_vnd=1,
                category="shopping",
                label="Scoped link test fixture",
            )
        )
        foreign_transfer_id = connection.execute(
            select(ledger_transactions.c.id).where(
                ledger_transactions.c.dataset_id == second_dataset.id,
                ledger_transactions.c.row_key == "l22:transfer:out",
            )
        ).scalar_one()
        local_incoming_id = connection.execute(
            select(ledger_transactions.c.id).where(
                ledger_transactions.c.dataset_id == first_dataset.id,
                ledger_transactions.c.row_key == existing_transfer.incoming_row_key,
            )
        ).scalar_one()
        with pytest.raises(LedgerLinkError, match="not found for this session"):
            pair_internal_transfer(
                connection,
                session_id=first["session_id"],
                dataset_id=first_dataset.id,
                transfer_code="cross-session-attempt",
                outgoing_transaction_id=foreign_transfer_id,
                incoming_transaction_id=local_incoming_id,
                source_account_id=first_accounts[0].id,
                destination_account_id=first_accounts[1].id,
            )

    first_account, second_account = first_accounts
    invalid_inserts = [
        ledger_transaction_accounts.insert().values(
            session_id=first["session_id"],
            dataset_id=first_dataset.id,
            account_id=first_account.id,
            row_key="foreign-only-source-row",
        ),
        ledger_transfer_pairs.insert().values(
            id=str(uuid4()),
            session_id=first["session_id"],
            dataset_id=first_dataset.id,
            transfer_code=f"foreign-{uuid4()}",
            outgoing_row_key="foreign-only-source-row",
            incoming_row_key=existing_transfer.incoming_row_key,
            source_account_id=first_account.id,
            destination_account_id=second_account.id,
        ),
        ledger_receivables.insert().values(
            id=str(uuid4()),
            session_id=first["session_id"],
            dataset_id=first_dataset.id,
            paid_on_behalf_row_key="foreign-only-source-row",
            amount_vnd=1,
        ),
        ledger_receivable_collections.insert().values(
            id=str(uuid4()),
            session_id=first["session_id"],
            dataset_id=first_dataset.id,
            receivable_id=receivable.id,
            row_key="foreign-only-source-row",
            amount_vnd=1,
        ),
        ledger_refund_links.insert().values(
            id=str(uuid4()),
            session_id=first["session_id"],
            dataset_id=first_dataset.id,
            original_row_key="foreign-only-source-row",
            refund_row_key=existing_refund.refund_row_key,
            amount_vnd=1,
        ),
    ]
    for statement in invalid_inserts:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(statement)
    engine.dispose()


def test_pre_0005_sqlite_keeps_classic_check_and_accepts_expanded_session(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'pre-0005.db'}"
    engine = create_engine(url)
    additive_tables = {
        ledger_extended_transaction_semantics.name,
        ledger_accounts.name,
        ledger_transaction_accounts.name,
        ledger_transfer_pairs.name,
        ledger_receivables.name,
        ledger_receivable_collections.name,
        ledger_refund_links.name,
    }
    old_schema_tables = [
        table for table in metadata.sorted_tables if table.name not in additive_tables
    ]
    metadata.create_all(engine, tables=old_schema_tables)
    old_session_id, old_snapshot_id = str(uuid4()), str(uuid4())
    with engine.begin() as connection:
        old_session = seed_demo_session(
            connection,
            session_id=old_session_id,
            snapshot_id=old_snapshot_id,
            profile_id="standard",
        )
        old_rows_before = connection.execute(
            select(
                ledger_transactions.c.id,
                ledger_transactions.c.row_key,
                ledger_transactions.c.transaction_date,
                ledger_transactions.c.direction,
                ledger_transactions.c.amount_vnd,
                ledger_transactions.c.category,
                ledger_transaction_semantics.c.transaction_type,
            )
            .select_from(
                ledger_transactions.join(
                    ledger_transaction_semantics,
                    ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
                )
            )
            .where(ledger_transactions.c.session_id == old_session_id)
            .order_by(ledger_transactions.c.row_key)
        ).all()
    engine.dispose()

    client = TestClient(create_app(url))
    expanded = client.post("/demo/session", json={"ledger_variant": "expanded"}).json()
    expanded_history = client.get("/ledger/history", headers=_headers(expanded)).json()
    old_history_response = client.get(
        "/ledger/history", headers=_headers({"token": old_session.token})
    )
    assert old_history_response.status_code == 200
    assert expanded_history["dataset"]["reconciles_to_seed_snapshot"] is True
    assert expanded_history["receivables"][0]["outstanding_vnd"] == 0

    engine = create_engine(url)
    with engine.connect() as connection:
        schema_sql = connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='ledger_transaction_semantics'"
        ).scalar_one()
        old_rows_after = connection.execute(
            select(
                ledger_transactions.c.id,
                ledger_transactions.c.row_key,
                ledger_transactions.c.transaction_date,
                ledger_transactions.c.direction,
                ledger_transactions.c.amount_vnd,
                ledger_transactions.c.category,
                ledger_transaction_semantics.c.transaction_type,
            )
            .select_from(
                ledger_transactions.join(
                    ledger_transaction_semantics,
                    ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
                )
            )
            .where(ledger_transactions.c.session_id == old_session_id)
            .order_by(ledger_transactions.c.row_key)
        ).all()
        expanded_dataset_id = connection.execute(
            select(demo_datasets.c.id).where(demo_datasets.c.session_id == expanded["session_id"])
        ).scalar_one()
        expanded_base_types = connection.execute(
            select(ledger_transaction_semantics.c.transaction_type)
            .select_from(
                ledger_transaction_semantics.join(
                    ledger_transactions,
                    ledger_transactions.c.id == ledger_transaction_semantics.c.transaction_id,
                )
            )
            .where(ledger_transactions.c.dataset_id == expanded_dataset_id)
        ).all()
        expanded_extended_types = connection.execute(
            select(ledger_extended_transaction_semantics.c.transaction_type)
            .select_from(
                ledger_extended_transaction_semantics.join(
                    ledger_transactions,
                    ledger_transactions.c.id
                    == ledger_extended_transaction_semantics.c.transaction_id,
                )
            )
            .where(ledger_transactions.c.dataset_id == expanded_dataset_id)
        ).all()
    engine.dispose()

    assert len(old_rows_before) == 1_440
    assert old_rows_after == old_rows_before
    assert "internal_transfer" not in schema_sql
    assert "receivable" not in schema_sql
    assert {row.transaction_type for row in expanded_base_types} <= {
        "salary_income",
        "freelance_income",
        "allowance_income",
        "expense",
    }
    assert {row.transaction_type for row in expanded_extended_types} == {
        "internal_transfer",
        "refund",
        "paid_on_behalf",
        "receivable",
    }
