"""Grain, join-cardinality, isolation, and reconciliation checks for the L3.2 mart."""

import hashlib
import os
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fintwin.db_schema import (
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
from fintwin.seed import SEED_VERSION, seed_demo_session
from fintwin.semantic.transaction_mart import build_transaction_mart
from sqlalchemy import and_, case, create_engine, func, select
from sqlalchemy.dialects import postgresql


def _engine_with_profiles(tmp_path, *profiles):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'transaction-mart.db'}")
    metadata.create_all(engine)
    session_ids = {}
    with engine.begin() as connection:
        for profile in profiles:
            session_id = f"mart-session-{profile}"
            seed_demo_session(
                connection,
                session_id=session_id,
                snapshot_id=f"mart-snapshot-{profile}",
                profile_id=profile,
            )
            session_ids[profile] = session_id
    return engine, session_ids


def _source_totals(connection, session_id):
    income = case(
        (ledger_transactions.c.direction == "income", ledger_transactions.c.amount_vnd),
        else_=0,
    )
    expense = case(
        (ledger_transactions.c.direction == "expense", ledger_transactions.c.amount_vnd),
        else_=0,
    )
    return connection.execute(
        select(
            func.count().label("transaction_count"),
            func.sum(income).label("income_vnd"),
            func.sum(expense).label("expense_vnd"),
        ).where(ledger_transactions.c.session_id == session_id)
    ).one()


def _mart_totals(connection, mart):
    fact = mart.fact_transaction
    income = case(
        (fact.c.direction == "income", fact.c.amount_vnd),
        else_=0,
    )
    expense = case(
        (fact.c.direction == "expense", fact.c.amount_vnd),
        else_=0,
    )
    return connection.execute(
        select(
            func.count().label("transaction_count"),
            func.sum(income).label("income_vnd"),
            func.sum(expense).label("expense_vnd"),
        ).select_from(fact)
    ).one()


def _joined_fact_count(connection, mart):
    joined = _join_dimensions(mart)
    return connection.execute(select(func.count()).select_from(joined)).scalar_one()


def _joined_fact_totals(connection, mart):
    fact = mart.fact_transaction
    joined = _join_dimensions(mart)
    income = case((fact.c.direction == "income", fact.c.amount_vnd), else_=0)
    expense = case((fact.c.direction == "expense", fact.c.amount_vnd), else_=0)
    return connection.execute(
        select(
            func.count().label("transaction_count"),
            func.sum(income).label("income_vnd"),
            func.sum(expense).label("expense_vnd"),
        ).select_from(joined)
    ).one()


def _join_dimensions(mart):
    fact = mart.fact_transaction
    return (
        fact.join(mart.dim_date, fact.c.date_key == mart.dim_date.c.date_key)
        .join(mart.dim_category, fact.c.category_key == mart.dim_category.c.category_key)
        .join(
            mart.dim_profile,
            and_(
                fact.c.dataset_key == mart.dim_profile.c.dataset_key,
                fact.c.session_id == mart.dim_profile.c.session_id,
            ),
        )
    )


def _orphan_count(connection, fact, dimension, condition, key):
    return connection.execute(
        select(func.count())
        .select_from(fact.outerjoin(dimension, condition))
        .where(key.is_(None))
    ).scalar_one()


def test_mart_has_one_fact_per_source_row_and_dimensions_do_not_fan_out(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard", "tight_budget")

    for profile_id, session_id in session_ids.items():
        mart = build_transaction_mart(session_id)
        assert mart.fact_transaction.name == "fact_transaction"
        assert mart.dim_date.name == "dim_date"
        assert mart.dim_category.name == "dim_category"
        assert mart.dim_profile.name == "dim_profile"

        with engine.connect() as connection:
            source = _source_totals(connection, session_id)
            manifest_count = connection.execute(
                select(demo_datasets.c.transaction_count).where(
                    demo_datasets.c.session_id == session_id
                )
            ).scalar_one()
            fact_totals = _mart_totals(connection, mart)
            joined_totals = _joined_fact_totals(connection, mart)
            fact_rows = connection.execute(select(mart.fact_transaction)).all()
            source_ids = connection.execute(
                select(ledger_transactions.c.id).where(
                    ledger_transactions.c.session_id == session_id
                )
            ).scalars().all()
            profile_rows = connection.execute(select(mart.dim_profile)).all()
            joined_count = _joined_fact_count(connection, mart)
            date_orphans = _orphan_count(
                connection,
                mart.fact_transaction,
                mart.dim_date,
                mart.fact_transaction.c.date_key == mart.dim_date.c.date_key,
                mart.dim_date.c.date_key,
            )
            category_orphans = _orphan_count(
                connection,
                mart.fact_transaction,
                mart.dim_category,
                mart.fact_transaction.c.category_key == mart.dim_category.c.category_key,
                mart.dim_category.c.category_key,
            )
            profile_orphans = _orphan_count(
                connection,
                mart.fact_transaction,
                mart.dim_profile,
                and_(
                    mart.fact_transaction.c.dataset_key == mart.dim_profile.c.dataset_key,
                    mart.fact_transaction.c.session_id == mart.dim_profile.c.session_id,
                ),
                mart.dim_profile.c.dataset_key,
            )
            dim_uniqueness = connection.execute(
                select(
                    func.count().label("row_count"),
                    func.count(func.distinct(mart.dim_profile.c.dataset_key)).label(
                        "dataset_count"
                    ),
                ).select_from(mart.dim_profile)
            ).one()

        assert fact_totals == source
        assert joined_totals == source
        assert source.transaction_count == manifest_count
        assert len(fact_rows) == len(source_ids) == source.transaction_count
        assert {row.source_transaction_id for row in fact_rows} == set(source_ids)
        assert len({row.source_transaction_id for row in fact_rows}) == len(fact_rows)
        assert all(row.session_id == session_id for row in fact_rows)
        assert all(type(row.amount_vnd) is int and row.amount_vnd > 0 for row in fact_rows)
        assert all(type(row.cash_movement_vnd) is int for row in fact_rows)
        assert sum(row.cash_movement_vnd for row in fact_rows) == (
            source.income_vnd - source.expense_vnd
        )
        assert all(row.transaction_type for row in fact_rows)
        assert joined_count == fact_totals.transaction_count
        assert (date_orphans, category_orphans, profile_orphans) == (0, 0, 0)
        assert dim_uniqueness.row_count == dim_uniqueness.dataset_count == 1
        assert len(profile_rows) == 1
        assert profile_rows[0].session_id == session_id
        assert profile_rows[0].profile_archetype == profile_id
        assert profile_rows[0].basis == "synthetic"
        assert profile_rows[0].seed_version == SEED_VERSION

    engine.dispose()


def test_mart_totals_match_each_session_and_sessions_are_isolated(tmp_path):
    engine, session_ids = _engine_with_profiles(tmp_path, "standard", "tight_budget")

    with engine.connect() as connection:
        standard_mart = build_transaction_mart(session_ids["standard"])
        tight_mart = build_transaction_mart(session_ids["tight_budget"])
        standard = _mart_totals(connection, standard_mart)
        tight = _mart_totals(connection, tight_mart)
        standard_rows = connection.execute(select(standard_mart.fact_transaction)).all()
        tight_rows = connection.execute(select(tight_mart.fact_transaction)).all()
        source_versions = connection.execute(
            select(demo_datasets.c.seed_version).where(
                demo_datasets.c.session_id.in_(list(session_ids.values()))
            )
        ).scalars().all()

    assert standard.transaction_count == 1_440
    assert tight.transaction_count == 1_456
    assert (standard.income_vnd, standard.expense_vnd) == (240_000_000, 216_000_000)
    assert (tight.income_vnd, tight.expense_vnd) == (144_000_000, 132_000_000)
    assert all(row.session_id == session_ids["standard"] for row in standard_rows)
    assert all(row.session_id == session_ids["tight_budget"] for row in tight_rows)
    assert {row.dataset_key for row in standard_rows}.isdisjoint(
        {row.dataset_key for row in tight_rows}
    )
    assert source_versions == [SEED_VERSION, SEED_VERSION]
    engine.dispose()


def test_mart_selectables_compile_for_postgresql():
    mart = build_transaction_mart("trusted-session")

    fact_sql = str(select(mart.fact_transaction).compile(dialect=postgresql.dialect()))
    date_sql = str(select(mart.dim_date).compile(dialect=postgresql.dialect()))

    assert "ledger_transaction_semantics" in fact_sql
    assert "ledger_extended_transaction_semantics" in fact_sql
    assert "COALESCE" in fact_sql.upper()
    assert "EXTRACT" in date_sql.upper()


def _insert_legacy_v2_rows(connection):
    session_id, snapshot_id, dataset_id = str(uuid4()), str(uuid4()), str(uuid4())
    token = "transaction-mart-legacy-token"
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
    connection.execute(
        ledger_transactions.insert(),
        [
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
        ],
    )
    return session_id


def test_mart_uses_legacy_type_fallback_after_sqlite_adds_sidecar(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'transaction-mart-legacy.db'}")
    legacy_tables = [
        table
        for table in metadata.sorted_tables
        if table.name
        not in {
            ledger_transaction_semantics.name,
            ledger_extended_transaction_semantics.name,
            ledger_accounts.name,
            ledger_transaction_accounts.name,
            ledger_transfer_pairs.name,
            ledger_receivables.name,
            ledger_receivable_collections.name,
            ledger_refund_links.name,
        }
    ]
    metadata.create_all(engine, tables=legacy_tables)
    with engine.begin() as connection:
        session_id = _insert_legacy_v2_rows(connection)

    # This is the additive startup path used for an existing v2 SQLite file.
    metadata.create_all(engine, checkfirst=True)
    with engine.connect() as connection:
        mart = build_transaction_mart(session_id)
        fact_rows = connection.execute(select(mart.fact_transaction)).all()
        profile = connection.execute(select(mart.dim_profile)).one()
        source = _source_totals(connection, session_id)
        joined_totals = _joined_fact_totals(connection, mart)
        sidecar_count = connection.execute(
            select(func.count()).select_from(ledger_transaction_semantics)
        ).scalar_one()

    assert [row.transaction_type for row in fact_rows] == ["salary_income", "expense"]
    assert [row.cash_movement_vnd for row in fact_rows] == [200, -25]
    assert joined_totals == source
    assert source.transaction_count == len(fact_rows) == 2
    assert (joined_totals.income_vnd, joined_totals.expense_vnd) == (200, 25)
    assert sidecar_count == 0
    assert profile.profile_archetype == "standard"
    assert profile.basis == "synthetic"
    assert profile.seed_version == "demo-ledger-v2"
    engine.dispose()


@pytest.mark.skipif(
    not os.environ.get("FINTWIN_POSTGRES_URL"), reason="PostgreSQL test URL not configured"
)
def test_postgres_mart_joins_dimensions_and_reconciles_inside_rollback():
    engine = create_engine(os.environ["FINTWIN_POSTGRES_URL"])
    session_id, snapshot_id = str(uuid4()), str(uuid4())
    connection = engine.connect()
    transaction = connection.begin()
    try:
        seed = seed_demo_session(
            connection,
            session_id=session_id,
            snapshot_id=snapshot_id,
            profile_id="steady_salary",
        )
        mart = build_transaction_mart(session_id)
        source = _source_totals(connection, session_id)
        fact_totals = _mart_totals(connection, mart)
        joined_totals = _joined_fact_totals(connection, mart)
        joined_count = _joined_fact_count(connection, mart)
        profile = connection.execute(select(mart.dim_profile)).one()
        manifest_count = connection.execute(
            select(demo_datasets.c.transaction_count).where(
                demo_datasets.c.session_id == session_id
            )
        ).scalar_one()

        assert fact_totals == source
        assert joined_totals == source
        assert joined_count == source.transaction_count == manifest_count == seed.transaction_count
        assert (joined_totals.income_vnd, joined_totals.expense_vnd) == (
            300_000_000,
            242_400_000,
        )
        assert profile.session_id == session_id
        assert profile.profile_archetype == "steady_salary"
        assert profile.basis == "synthetic"
        assert profile.seed_version == SEED_VERSION
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()
