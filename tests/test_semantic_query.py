"""IL03 typed semantic query boundary over a session's synthetic ledger."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fintwin.db_schema import (
    demo_datasets,
    financial_snapshots,
    ledger_reconciliation_drafts,
    ledger_reconciliation_entries,
    ledger_transactions,
    metadata,
    sessions,
)
from fintwin.seed import seed_demo_session
from fintwin.semantic.query import (
    InvalidReadToolArguments,
    LedgerPeriodNotCovered,
    SemanticQuery,
    StaleReadSnapshot,
    execute_semantic_query,
)
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select


def _seeded_engine(tmp_path, *, ledger_variant="classic", session_id="query-session"):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'semantic-query.db'}")
    metadata.create_all(engine)
    snapshot_id = f"{session_id}-snapshot"
    with engine.begin() as connection:
        seed_demo_session(
            connection,
            session_id=session_id,
            snapshot_id=snapshot_id,
            ledger_variant=ledger_variant,
        )
    return engine, session_id, snapshot_id


def _query(operation, start="2026-10-01", end="2026-10-31", **kwargs):
    return SemanticQuery(
        operation=operation,
        start_date=start,
        end_date=end,
        **kwargs,
    )


def _insert_confirmed_reconciliation(connection, *, session_id, snapshot_id, transaction_date):
    dataset = connection.execute(
        select(demo_datasets.c.id).where(demo_datasets.c.session_id == session_id)
    ).one()
    draft_id = str(uuid4())
    entry_id = str(uuid4())
    now = datetime.now(UTC)
    connection.execute(
        ledger_reconciliation_drafts.insert().values(
            id=draft_id,
            session_id=session_id,
            dataset_id=dataset.id,
            base_snapshot_id=snapshot_id,
            base_version=1,
            transaction_date=transaction_date,
            result_json={},
            status="committed",
            created_at=now,
            expires_at=now + timedelta(days=1),
        )
    )
    connection.execute(
        ledger_reconciliation_entries.insert().values(
            id=str(uuid4()),
            session_id=session_id,
            dataset_id=dataset.id,
            reconciliation_draft_id=draft_id,
            entry_id=entry_id,
            transaction_date=transaction_date,
            direction="expense",
            amount_vnd=12_345,
            category="food",
        )
    )
    return entry_id


def _insert_pending_reconciliation_draft(connection, *, session_id, snapshot_id, transaction_date):
    dataset = connection.execute(
        select(demo_datasets.c.id).where(demo_datasets.c.session_id == session_id)
    ).one()
    now = datetime.now(UTC)
    connection.execute(
        ledger_reconciliation_drafts.insert().values(
            id=str(uuid4()),
            session_id=session_id,
            dataset_id=dataset.id,
            base_snapshot_id=snapshot_id,
            base_version=1,
            transaction_date=transaction_date,
            result_json={},
            status="pending",
            created_at=now,
            expires_at=now + timedelta(days=1),
        )
    )


def test_semantic_query_model_is_strict_and_rejects_unbounded_or_unknown_fields():
    with pytest.raises(ValidationError):
        SemanticQuery(
            operation="list",
            start_date="2026-10-01",
            end_date="2026-10-31",
            session_id="model-must-not-pick-owner",
        )
    with pytest.raises(ValidationError):
        SemanticQuery(operation="count", start_date="2026-10-01", end_date="2026-10-31", limit="4")
    with pytest.raises(ValidationError):
        SemanticQuery(operation="count", start_date="20261001", end_date="2026-10-31")
    with pytest.raises(ValidationError):
        SemanticQuery(operation="count", start_date="2026-10-01", end_date="2026-09-30")
    with pytest.raises(ValidationError):
        SemanticQuery(operation="list", start_date="2026-10-01", end_date="2026-10-31", limit=21)
    with pytest.raises(ValidationError):
        SemanticQuery(operation="count", start_date="2026-10-01", end_date="2026-10-31", limit=5)
    with pytest.raises(ValidationError):
        SemanticQuery(operation="forecast", start_date="2026-10-01", end_date="2026-10-31")
    with pytest.raises(ValidationError):
        SemanticQuery(
            operation="count",
            start_date="2026-10-01",
            end_date="2026-10-31",
            transaction_type="income",
        )
    with pytest.raises(ValidationError):
        SemanticQuery(
            operation="metric",
            start_date="2026-10-01",
            end_date="2026-10-31",
            metric="actual_expense",
            transaction_type="expense",
        )
    with pytest.raises(ValidationError):
        SemanticQuery(operation="forecast", transaction_type="expense")


def test_count_and_list_include_confirmed_reconciliation_and_minimal_projection(tmp_path):
    engine, session_id, snapshot_id = _seeded_engine(tmp_path)
    with engine.begin() as connection:
        _insert_confirmed_reconciliation(
            connection,
            session_id=session_id,
            snapshot_id=snapshot_id,
            transaction_date=date(2026, 10, 31),
        )
        _insert_pending_reconciliation_draft(
            connection,
            session_id=session_id,
            snapshot_id=snapshot_id,
            transaction_date=date(2026, 10, 31),
        )
        seeded_count = connection.execute(
            select(func.count())
            .select_from(ledger_transactions)
            .where(
                ledger_transactions.c.session_id == session_id,
                ledger_transactions.c.transaction_date == date(2026, 10, 31),
                ledger_transactions.c.category == "food",
                ledger_transactions.c.direction == "expense",
            )
        ).scalar_one()
        count = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("count", "2026-10-31", "2026-10-31", category="food", direction="expense"),
        )
        result = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query(
                "list", "2026-10-31", "2026-10-31", category="food", direction="expense", limit=3
            ),
        )

    assert count["count"] == seeded_count + 1
    assert count["source"]["basis"] == "synthetic"
    assert count["source"]["history_scope"] == "seed_plus_confirmed_reconciliation"
    assert count["source"]["source_table"] == "ledger_transactions+ledger_reconciliation_entries"
    assert count["source"]["count_grain"] == "ledger_movement_row"
    assert "each internal-transfer leg" in count["source"]["transfer_policy"]
    assert result["count"] == count["count"]
    assert result["returned"] == min(3, result["count"])
    assert set(result["transactions"][0]) == {"date", "category", "type", "direction", "amount_vnd"}
    assert any(
        row["amount_vnd"] == 12_345 and row["type"] == "expense" for row in result["transactions"]
    )


def test_count_grouping_and_list_are_bounded_and_stably_ordered(tmp_path):
    engine, session_id, snapshot_id = _seeded_engine(tmp_path, ledger_variant="expanded")
    with engine.connect() as connection:
        grouped = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("count", group_by="month"),
        )
        same_month_again = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("count", group_by="month"),
        )
        listed = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("list", limit=5),
        )
        transfer_day = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("list", "2026-10-09", "2026-10-09"),
        )

    assert grouped["count"] == sum(group["count"] for group in grouped["groups"])
    assert grouped["groups"] == same_month_again["groups"]
    assert all(len(group["key"]) == 7 for group in grouped["groups"])
    assert listed["returned"] == listed["limit"] == 5
    assert listed["has_more"] is True
    assert [row["date"] for row in listed["transactions"]] == sorted(
        (row["date"] for row in listed["transactions"]), reverse=True
    )
    assert sum(row["type"] == "internal_transfer" for row in transfer_day["transactions"]) == 2
    assert transfer_day["count"] >= 2


def test_count_and_list_filter_on_canonical_transaction_type(tmp_path):
    engine, session_id, snapshot_id = _seeded_engine(tmp_path, ledger_variant="expanded")
    with engine.connect() as connection:
        counted = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("count", transaction_type="internal_transfer"),
        )
        grouped = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("count", transaction_type="internal_transfer", group_by="date"),
        )
        listed = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("list", transaction_type="internal_transfer", limit=5),
        )
        outgoing = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query(
                "count",
                category="shopping",
                direction="expense",
                transaction_type="internal_transfer",
            ),
        )

    # The canonical type selects both legs; direction further narrows that set
    # without changing the one-row-per-movement count grain.
    assert counted["count"] == 2
    assert grouped["groups"] == [{"key": "2026-10-09", "count": 2}]
    assert listed["count"] == 2
    assert listed["returned"] == 2
    assert {row["type"] for row in listed["transactions"]} == {"internal_transfer"}
    assert {row["direction"] for row in listed["transactions"]} == {"expense", "income"}
    assert outgoing["count"] == 1

    with engine.connect() as connection, pytest.raises(InvalidReadToolArguments):
        execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            {
                "operation": "metric",
                "start_date": "2026-10-01",
                "end_date": "2026-10-31",
                "metric": "actual_expense",
                "transaction_type": "expense",
            },
        )


def test_metric_and_forecast_delegate_to_shared_read_registry_with_provenance(tmp_path):
    engine, session_id, snapshot_id = _seeded_engine(tmp_path)
    with engine.connect() as connection:
        metric = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("metric", metric="actual_expense", group_by="category"),
        )
        forecast = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            SemanticQuery(operation="forecast"),
        )

    assert metric["value"] == 18_000_000
    assert metric["unit"] == "vnd"
    assert metric["metric_version"] == "v2"
    assert sum(group["value"] for group in metric["groups"]) == metric["value"]
    assert metric["provenance"]["ledger_snapshot_id"] == snapshot_id
    assert forecast["forecast_month"]
    assert forecast["predicted_cash_outflow_vnd"] >= forecast["predicted_expense_vnd"]
    assert forecast["provenance"]["ledger_snapshot_id"] == snapshot_id
    assert forecast["provenance"]["source"] == "ledger"
    assert isinstance(forecast["provenance"]["cutoff"], str)


def test_queries_reject_manifest_overrun_stale_snapshot_and_unknown_category(tmp_path):
    engine, session_id, snapshot_id = _seeded_engine(tmp_path)
    with engine.connect() as connection:
        with pytest.raises(LedgerPeriodNotCovered):
            execute_semantic_query(
                connection,
                session_id,
                snapshot_id,
                _query("count", "2026-11-01", "2026-11-01"),
            )
        with pytest.raises(StaleReadSnapshot):
            execute_semantic_query(
                connection,
                session_id,
                "another-snapshot",
                _query("count"),
            )
        with pytest.raises(InvalidReadToolArguments):
            execute_semantic_query(
                connection,
                session_id,
                snapshot_id,
                _query("count", category="food' OR 1=1 --"),
            )


def test_date_coverage_is_capped_by_the_pinned_current_snapshot(tmp_path):
    engine, session_id, _snapshot_id = _seeded_engine(tmp_path)
    next_snapshot_id = f"{session_id}-snapshot-v2"
    with engine.begin() as connection:
        connection.execute(
            financial_snapshots.insert().values(
                id=next_snapshot_id,
                session_id=session_id,
                version=2,
                as_of_date=date(2026, 10, 15),
                balance_vnd=10_000_000,
                reserve_vnd=1_000_000,
            )
        )
        connection.execute(
            sessions.update()
            .where(sessions.c.id == session_id)
            .values(current_snapshot_id=next_snapshot_id, version=2)
        )

    with engine.connect() as connection, pytest.raises(LedgerPeriodNotCovered) as exc_info:
        execute_semantic_query(
            connection,
            session_id,
            next_snapshot_id,
            _query("count", "2026-10-16", "2026-10-16"),
        )

    assert exc_info.value.covered_end == date(2026, 10, 15)


def test_list_can_order_by_amount_and_order_by_is_rejected_elsewhere(tmp_path):
    engine, session_id, snapshot_id = _seeded_engine(tmp_path)
    with engine.connect() as connection:
        largest = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("list", direction="expense", limit=5, order_by="amount_desc"),
        )
        newest = execute_semantic_query(
            connection, session_id, snapshot_id, _query("list", direction="expense", limit=5)
        )

    amounts = [row["amount_vnd"] for row in largest["transactions"]]
    assert amounts == sorted(amounts, reverse=True)
    assert largest["order_by"] == "amount_desc"
    assert newest["order_by"] == "date_desc"
    assert largest["count"] == newest["count"]
    for operation, extra in (("count", {}), ("metric", {"metric": "net_cashflow"})):
        with pytest.raises(ValidationError):
            _query(operation, order_by="amount_desc", **extra)
    with pytest.raises(ValidationError):
        SemanticQuery(operation="forecast", order_by="amount_desc")


def test_top_counterparties_rank_gross_amounts_and_report_what_is_unattributed(tmp_path):
    engine, session_id, snapshot_id = _seeded_engine(tmp_path, ledger_variant="expanded")
    with engine.connect() as connection:
        spent = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("top_counterparties", "2026-08-01", "2026-10-31", limit=3),
        )
        housing = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("top_counterparties", "2026-08-01", "2026-10-31", category="housing"),
        )
        earned = execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("top_counterparties", "2026-08-01", "2026-10-31", direction="income"),
        )

    assert spent["direction"] == "expense"
    assert 1 <= len(spent["groups"]) <= 3
    amounts = [group["amount_vnd"] for group in spent["groups"]]
    assert amounts == sorted(amounts, reverse=True)
    assert spent["attributed_vnd"] + spent["unattributed_vnd"] == spent["total_vnd"]
    assert sum(amounts) <= spent["attributed_vnd"] <= spent["total_vnd"]
    assert all(0 < group["share_bp"] <= 10_000 for group in spent["groups"])
    assert "fictional" in spent["source"]["counterparty_scope"]
    assert len({group["alias"] for group in housing["groups"]}) == len(housing["groups"]) >= 1
    assert earned["direction"] == "income"
    assert earned["groups"] and all(
        group["kind"] in {"employer", "client", "person"} for group in earned["groups"]
    )
    text = str((spent, housing, earned))
    for forbidden in ("session_id", "dataset_id", "counterparty_id", "row_key"):
        assert forbidden not in text


def test_top_counterparties_reject_unsupported_fields_and_uncovered_periods(tmp_path):
    engine, session_id, snapshot_id = _seeded_engine(tmp_path)
    for extra in ({"group_by": "month"}, {"transaction_type": "expense"}, {"metric": "total_income"}):
        with pytest.raises(ValidationError):
            _query("top_counterparties", **extra)
    with engine.connect() as connection, pytest.raises(LedgerPeriodNotCovered):
        execute_semantic_query(
            connection,
            session_id,
            snapshot_id,
            _query("top_counterparties", "2026-11-01", "2026-11-30"),
        )
