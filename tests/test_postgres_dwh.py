"""The `dwh` star schema must reconcile with the ledger it is rebuilt from."""

import os
from uuid import uuid4

import pytest
from fintwin.seed import seed_demo_session
from sqlalchemy import create_engine, text

pytestmark = pytest.mark.skipif(
    not os.environ.get("FINTWIN_POSTGRES_URL"), reason="PostgreSQL test URL not configured"
)

_PER_DATASET = text(
    """
    SELECT dd.ledger_variant,
           dd.opening_balance_vnd,
           (SELECT count(*) FROM public.ledger_transactions t
             WHERE t.dataset_id = dd.dataset_id) AS ledger_rows,
           count(f.transaction_id) AS fact_rows,
           coalesce(sum(f.cash_movement_vnd), 0) AS net_vnd,
           count(*) FILTER (WHERE f.transaction_type_key = -1) AS unknown_type_rows,
           count(*) FILTER (WHERE f.account_key <> -1) AS account_rows,
           (SELECT count(*) FROM public.ledger_transaction_accounts ta
             WHERE ta.dataset_id = dd.dataset_id) AS ledger_account_rows,
           (SELECT s.balance_vnd FROM public.financial_snapshots s
             JOIN public.demo_datasets d ON d.snapshot_id = s.id
             WHERE d.id = dd.dataset_id) AS snapshot_balance_vnd
    FROM dwh.dim_dataset dd
    LEFT JOIN dwh.fact_transaction f ON f.dataset_key = dd.dataset_key
    WHERE dd.session_id = :session_id
    GROUP BY dd.dataset_key
    """
)


def test_dwh_refresh_reconciles_with_ledger_and_is_repeatable():
    engine = create_engine(os.environ["FINTWIN_POSTGRES_URL"])
    seeded = {}
    with engine.begin() as connection:
        for variant in ("classic", "expanded"):
            session_id = str(uuid4())
            seed_demo_session(
                connection,
                session_id=session_id,
                snapshot_id=str(uuid4()),
                ledger_variant=variant,
            )
            seeded[variant] = session_id

    for _ in range(2):
        with engine.begin() as connection:
            connection.execute(text("SELECT dwh.refresh()"))
        with engine.connect() as connection:
            for variant, session_id in seeded.items():
                row = connection.execute(_PER_DATASET, {"session_id": session_id}).one()
                assert row.ledger_variant == variant
                assert row.fact_rows == row.ledger_rows > 0
                assert row.unknown_type_rows == 0
                assert row.opening_balance_vnd + row.net_vnd == row.snapshot_balance_vnd
                assert row.account_rows == row.ledger_account_rows
                assert (row.account_rows > 0) == (variant == "expanded")
    engine.dispose()
