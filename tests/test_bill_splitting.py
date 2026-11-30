"""Structured bill allocation, ledger linking, and idempotent confirmation."""

from calendar import monthrange
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from fintwin.app import create_app
from fintwin.bill_splitting import build_bill_split_preview
from fintwin.db_schema import (
    demo_datasets,
    ledger_accounts,
    ledger_bill_splits,
    ledger_extended_transaction_semantics,
    ledger_receivables,
    ledger_transaction_accounts,
    ledger_transaction_semantics,
    ledger_transactions,
)
from fintwin.ledger import record_receivable_collection
from sqlalchemy import create_engine, func, insert, select


def _db_url(tmp_path, name="bill-split.db"):
    return f"sqlite+pysqlite:///{tmp_path / name}"


def _setup(tmp_path, *, name="bill-split.db", count=1):
    url = _db_url(tmp_path, name)
    api = TestClient(create_app(url))
    sessions = []
    for _ in range(count):
        body = api.post("/demo/session", json={"ledger_variant": "expanded"}).json()
        sessions.append((body, {"Authorization": f"Bearer {body['token']}"}))
    return url, api, sessions


def _bill_body(api, headers, source_transaction_id, *, amount_food=900_000, amount_drinks=300_000):
    profile = api.get("/profile", headers=headers).json()
    return {
        "source_transaction_id": source_transaction_id,
        "payer_participant_id": "payer",
        "participants": [
            {"participant_id": "payer"},
            {"participant_id": "a"},
            {"participant_id": "b"},
            {"participant_id": "c"},
        ],
        "items": [
            {
                "item_id": "food",
                "amount_vnd": amount_food,
                "owner_participant_ids": ["payer", "a", "b", "c"],
            },
            {
                "item_id": "drinks",
                "amount_vnd": amount_drinks,
                "owner_participant_ids": ["a", "b", "c"],
            },
        ],
        "base_snapshot_id": profile["snapshot_id"],
        "base_version": profile["version"],
    }


def _insert_source_expense(url, session_id, *, row_key="bill-source", amount_vnd=1_200_000):
    engine = create_engine(url)
    transaction_id = str(uuid4())
    with engine.begin() as connection:
        dataset = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == session_id)
        ).mappings().one()
        account_id = connection.execute(
            select(ledger_accounts.c.id)
            .where(
                ledger_accounts.c.session_id == session_id,
                ledger_accounts.c.dataset_id == dataset["id"],
            )
            .limit(1)
        ).scalar_one()
        transaction_date = dataset["history_end"] - timedelta(days=5)
        connection.execute(
            insert(ledger_transactions).values(
                id=transaction_id,
                session_id=session_id,
                dataset_id=dataset["id"],
                row_key=row_key,
                transaction_date=transaction_date,
                direction="expense",
                amount_vnd=amount_vnd,
                category="food",
                label="Structured bill fixture",
            )
        )
        connection.execute(
            insert(ledger_transaction_semantics).values(
                transaction_id=transaction_id,
                transaction_type="expense",
            )
        )
        connection.execute(
            insert(ledger_transaction_accounts).values(
                row_key=row_key,
                session_id=session_id,
                dataset_id=dataset["id"],
                account_id=account_id,
            )
        )
    engine.dispose()
    return transaction_id, transaction_date


def _metric(api, headers, *, metric, period):
    response = api.post(
        "/tools/query-metric",
        headers=headers,
        json={"metric": metric, "source": "ledger", "period": period},
    )
    assert response.status_code == 200, response.text
    return response.json()["value"]


def test_bill_allocator_reconciles_example_and_integer_remainders():
    preview = build_bill_split_preview(
        participant_ids=["payer", "a", "b", "c"],
        payer_participant_id="payer",
        items=[
            {
                "item_id": "food",
                "amount_vnd": 900_000,
                "owner_participant_ids": ["payer", "a", "b", "c"],
            },
            {
                "item_id": "drinks",
                "amount_vnd": 300_000,
                "owner_participant_ids": ["a", "b", "c"],
            },
        ],
    )
    assert preview["total_vnd"] == 1_200_000
    assert preview["payer_share_vnd"] == 225_000
    assert preview["receivable_vnd"] == 975_000
    assert {row["participant_id"]: row["share_vnd"] for row in preview["participants"]} == {
        "a": 325_000,
        "b": 325_000,
        "c": 325_000,
        "payer": 225_000,
    }

    remainder_preview = build_bill_split_preview(
        participant_ids=["payer", "a"],
        payer_participant_id="payer",
        items=[
            {"item_id": "odd", "amount_vnd": 3, "owner_participant_ids": ["payer", "a"]}
        ],
    )
    assert remainder_preview["items"][0]["shares"] == [
        {"participant_id": "a", "share_vnd": 2},
        {"participant_id": "payer", "share_vnd": 1},
    ]
    assert all(row["share_vnd"] >= 0 for row in remainder_preview["participants"])
    assert sum(row["share_vnd"] for row in remainder_preview["participants"]) == 3


def test_bill_draft_confirm_replay_metrics_and_partial_full_collection(tmp_path):
    url, api, [(session, headers)] = _setup(tmp_path)
    base_profile = api.get("/profile", headers=headers).json()
    source_id, source_date = _insert_source_expense(url, session["session_id"])
    month_start = source_date.replace(day=1)
    month_end = source_date.replace(day=monthrange(source_date.year, source_date.month)[1])
    period = f"{month_start.isoformat()}:{month_end.isoformat()}"
    expense_before = _metric(api, headers, metric="actual_expense", period=period)
    outflow_before = _metric(api, headers, metric="cash_outflow", period=period)
    engine = create_engine(url)
    with engine.connect() as connection:
        transaction_count_before = connection.execute(
            select(func.count()).select_from(ledger_transactions).where(
                ledger_transactions.c.session_id == session["session_id"]
            )
        ).scalar_one()

    draft_response = api.post(
        "/bills/drafts", headers=headers, json=_bill_body(api, headers, source_id)
    )
    assert draft_response.status_code == 200, draft_response.text
    draft = draft_response.json()
    preview = draft["preview"]
    assert draft["status"] == "pending"
    assert preview["total_vnd"] == 1_200_000
    assert preview["payer_share_vnd"] == 225_000
    assert preview["receivable_vnd"] == 975_000
    assert preview["cash_movement_added"] is False
    assert sum(row["share_vnd"] for row in preview["participants"]) == preview["total_vnd"]

    confirm_headers = headers | {"Idempotency-Key": "bill-confirm-1"}
    first = api.post(
        f"/bills/drafts/{draft['bill_draft_id']}/confirm", headers=confirm_headers
    )
    replay = api.post(
        f"/bills/drafts/{draft['bill_draft_id']}/confirm", headers=confirm_headers
    )
    assert first.status_code == 200, first.text
    assert replay.status_code == 200
    assert replay.json() == first.json()
    receipt = first.json()
    assert receipt["status"] == "committed"
    assert receipt["receivable_vnd"] == 975_000
    assert receipt["cash_movement_added"] is False
    assert receipt["version"] == base_profile["version"] + 1
    updated_profile = api.get("/profile", headers=headers).json()
    assert updated_profile["snapshot_id"] == base_profile["snapshot_id"]
    assert updated_profile["version"] == receipt["version"]

    expense_after = _metric(api, headers, metric="actual_expense", period=period)
    outflow_after = _metric(api, headers, metric="cash_outflow", period=period)
    assert expense_before - expense_after == 975_000
    assert outflow_after == outflow_before
    grouped = api.post(
        "/tools/query-metric",
        headers=headers,
        json={
            "metric": "actual_expense",
            "source": "ledger",
            "period": period,
            "group_by": "category",
        },
    )
    assert grouped.status_code == 200, grouped.text
    assert sum(row["value"] for row in grouped.json()["groups"]) == expense_after
    with engine.connect() as connection:
        transaction_count_after = connection.execute(
            select(func.count()).select_from(ledger_transactions).where(
                ledger_transactions.c.session_id == session["session_id"]
            )
        ).scalar_one()
        bill_rows = connection.execute(
            select(ledger_bill_splits).where(
                ledger_bill_splits.c.session_id == session["session_id"]
            )
        ).all()
        receivable_rows = connection.execute(
            select(ledger_receivables).where(
                ledger_receivables.c.id == receipt["receivable_id"]
            )
        ).all()
    assert transaction_count_after == transaction_count_before
    assert len(bill_rows) == len(receivable_rows) == 1
    assert receivable_rows[0].amount_vnd == 975_000

    history = api.get("/ledger/history", headers=headers).json()
    receivable = next(
        row for row in history["receivables"] if row["receivable_id"] == receipt["receivable_id"]
    )
    assert receivable["collected_vnd"] == 0
    assert receivable["outstanding_vnd"] == 975_000
    assert len(history["bill_splits"]) == 1

    dataset_id, source_row_key = None, None
    with engine.connect() as connection:
        dataset_id = connection.execute(
            select(demo_datasets.c.id).where(demo_datasets.c.session_id == session["session_id"])
        ).scalar_one()
        source_row_key = connection.execute(
            select(ledger_transactions.c.row_key).where(
                ledger_transactions.c.id == source_id
            )
        ).scalar_one()
        account_id = connection.execute(
            select(ledger_transaction_accounts.c.account_id).where(
                ledger_transaction_accounts.c.session_id == session["session_id"],
                ledger_transaction_accounts.c.row_key == source_row_key,
            )
        ).scalar_one()

    for index, amount_vnd in enumerate((500_000, 475_000), start=1):
        transaction_id = str(uuid4())
        row_key = f"bill-collection-{index}"
        with engine.begin() as connection:
            connection.execute(
                insert(ledger_transactions).values(
                    id=transaction_id,
                    session_id=session["session_id"],
                    dataset_id=dataset_id,
                    row_key=row_key,
                    transaction_date=source_date + timedelta(days=index),
                    direction="income",
                    amount_vnd=amount_vnd,
                    category="salary",
                    label="Bill collection fixture",
                )
            )
            connection.execute(
                insert(ledger_extended_transaction_semantics).values(
                    transaction_id=transaction_id,
                    transaction_type="receivable",
                )
            )
            connection.execute(
                insert(ledger_transaction_accounts).values(
                    row_key=row_key,
                    session_id=session["session_id"],
                    dataset_id=dataset_id,
                    account_id=account_id,
                )
            )
            record_receivable_collection(
                connection,
                session_id=session["session_id"],
                dataset_id=dataset_id,
                receivable_id=receipt["receivable_id"],
                transaction_id=transaction_id,
            )
        updated = api.get("/ledger/history", headers=headers).json()
        summary = next(
            row
            for row in updated["receivables"]
            if row["receivable_id"] == receipt["receivable_id"]
        )
        assert summary["collected_vnd"] == sum((500_000, 475_000)[:index])
        assert summary["outstanding_vnd"] == 975_000 - summary["collected_vnd"]
    assert summary["outstanding_vnd"] == 0
    engine.dispose()


def test_bill_split_rejects_foreign_stale_and_conflicting_sources(tmp_path):
    url, api, [(first_session, first_headers), (_, second_headers)] = _setup(
        tmp_path, name="bill-scope.db", count=2
    )
    source_id, _ = _insert_source_expense(url, first_session["session_id"])
    foreign_request = _bill_body(api, second_headers, source_id)
    foreign = api.post("/bills/drafts", headers=second_headers, json=foreign_request)
    assert foreign.status_code == 404

    own_request = _bill_body(api, first_headers, source_id)
    stale_request = {**own_request, "base_snapshot_id": str(uuid4())}
    stale = api.post("/bills/drafts", headers=first_headers, json=stale_request)
    assert stale.status_code == 409

    own_request["items"][0]["amount_vnd"] = "900000"
    invalid_amount = api.post("/bills/drafts", headers=first_headers, json=own_request)
    assert invalid_amount.status_code == 422

    body = _bill_body(api, first_headers, source_id)
    draft_response = api.post("/bills/drafts", headers=first_headers, json=body)
    assert draft_response.status_code == 200, draft_response.text
    draft = draft_response.json()
    profile = api.get("/profile", headers=first_headers).json()
    profile_draft = api.post(
        "/profile/drafts",
        headers=first_headers,
        json={
            "balance_vnd": profile["balance_vnd"],
            "reserve_vnd": profile["reserve_vnd"],
            "as_of": profile["as_of"],
            "items": profile["items"],
            "goals": profile["goals"],
            "base_snapshot_id": profile["snapshot_id"],
            "base_version": profile["version"],
        },
    ).json()
    profile_commit = api.post(
        f"/profile/drafts/{profile_draft['draft_id']}/confirm",
        headers=first_headers | {"Idempotency-Key": "bill-stale-profile"},
    )
    assert profile_commit.status_code == 200
    stale_confirm = api.post(
        f"/bills/drafts/{draft['bill_draft_id']}/confirm",
        headers=first_headers | {"Idempotency-Key": "bill-stale-confirm"},
    )
    assert stale_confirm.status_code == 409

    # Restore the current profile base and complete the source's one allowed split.
    current_profile = api.get("/profile", headers=first_headers).json()
    new_body = _bill_body(api, first_headers, source_id)
    new_body["base_snapshot_id"] = current_profile["snapshot_id"]
    new_body["base_version"] = current_profile["version"]
    fresh_draft = api.post("/bills/drafts", headers=first_headers, json=new_body).json()
    committed = api.post(
        f"/bills/drafts/{fresh_draft['bill_draft_id']}/confirm",
        headers=first_headers | {"Idempotency-Key": "bill-source-conflict"},
    )
    assert committed.status_code == 200
    duplicate_source = api.post("/bills/drafts", headers=first_headers, json=new_body)
    assert duplicate_source.status_code == 409
    replay_with_other_key = api.post(
        f"/bills/drafts/{fresh_draft['bill_draft_id']}/confirm",
        headers=first_headers | {"Idempotency-Key": "bill-source-conflict-second"},
    )
    assert replay_with_other_key.status_code == 409
