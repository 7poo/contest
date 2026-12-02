"""Repeatable, explicitly synthetic demo profiles and historical ledger.

The `standard` profile preserves the original B01 snapshot and cashflow
fixture exactly. All four fixed financial-shape profiles provide twelve
completed months of transaction history for UI demos and pipeline/backtest
wiring. Each calendar day has three to five ledger rows, with monthly income
and expense category totals kept at their fixture values. They do not
represent real people and must never be used to claim real-user model
accuracy. A session's dataset and ledger are inserted in the same database
transaction as its session and opening snapshot.

The seed only creates sessions, snapshots, cashflow items, goals, a dataset
manifest, and synthetic ledger rows. It never creates plans/drafts or
commits a financial write outside the existing draft -> confirmation path.
"""

from __future__ import annotations

import calendar
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import select
from sqlalchemy.engine import Connection

from .db_schema import (
    EXTENDED_LEDGER_TRANSACTION_TYPES,
    LEDGER_EXPENSE_CATEGORIES,
    LEDGER_INCOME_CATEGORY_TYPES,
    SUPPORTED_LEDGER_TRANSACTION_TYPES,
    UNSUPPORTED_LEDGER_TRANSACTION_TYPES,
    cashflow_items,
    demo_datasets,
    financial_snapshots,
    goals,
    ledger_extended_transaction_semantics,
    ledger_transaction_semantics,
    ledger_transactions,
    sessions,
)
from .ledger import (
    assign_transaction_account,
    create_account,
    create_receivable,
    link_refund,
    pair_internal_transfer,
    record_receivable_collection,
)
from .seed_context import seed_profile_context

SEED_VERSION = "demo-ledger-v2"
EXPANDED_SEED_VERSION = "demo-ledger-expanded-v1"
LEDGER_VARIANTS = frozenset({"classic", "expanded"})
DEMO_SESSION_TTL = timedelta(hours=24)
DEMO_AS_OF_DATE = date(2026, 11, 28)
HISTORY_MONTHS = 12

_DAILY_SPENDING_CATEGORIES = frozenset({"food", "transport", "lifestyle"})


class UnsupportedTransactionType(ValueError):
    """Raised when this ledger slice cannot safely assign transaction semantics."""


def infer_legacy_transaction_type(direction: str, category: str) -> str:
    """Infer a supported canonical type from an old `(direction, category)` pair."""
    if direction == "income" and category in LEDGER_INCOME_CATEGORY_TYPES:
        return LEDGER_INCOME_CATEGORY_TYPES[category]
    if direction == "expense" and category in LEDGER_EXPENSE_CATEGORIES:
        return "expense"
    raise UnsupportedTransactionType(
        f"cannot infer a supported transaction type for {direction!r}/{category!r}"
    )


# Income-direction-only and expense-direction-only business types. Everything
# not listed here (currently only `internal_transfer`) may legitimately carry
# either direction -- see its row in `docs/architecture-intelligence-layers.md`
# ("Grain giao dịch và hợp đồng canonical"): a bucket move can be a "leg out"
# (expense direction) or, if seeded standalone, a "leg in" (income direction).
_INCOME_DIRECTION_ONLY_TYPES = frozenset(
    {"salary_income", "freelance_income", "allowance_income", "refund", "receivable"}
)
_EXPENSE_DIRECTION_ONLY_TYPES = frozenset(
    {"expense", "debt_principal_repayment", "paid_on_behalf"}
)


def cash_movement_vnd(direction: str, amount_vnd: int, transaction_type: str) -> int:
    """Return signed movement for a supported type using the existing direction field."""
    _require_positive_vnd(amount_vnd)
    _require_supported_transaction_type(transaction_type)
    if direction == "income":
        if transaction_type in _EXPENSE_DIRECTION_ONLY_TYPES:
            raise ValueError(f"{transaction_type!r} transaction type requires expense direction")
        return amount_vnd
    if direction == "expense":
        if transaction_type in _INCOME_DIRECTION_ONLY_TYPES:
            raise ValueError(f"{transaction_type!r} transaction type requires income direction")
        return -amount_vnd
    raise ValueError(f"unsupported cash direction {direction!r}")


def spending_vnd(transaction_type: str, direction: str, amount_vnd: int) -> int:
    """Return this row's contribution to consumption-expense spending.

    Cash movement and spending are separate measures (see `cash_movement_vnd`).
    `expense` is ordinary consumption spending (positive). `refund` nets
    against a prior expense and returns a *negative* amount so a caller
    summing `spending_vnd()` over a period gets the same "net of refund"
    total `semantic/registry.py`'s `actual_expense` metric computes.
    `internal_transfer`, `debt_principal_repayment`, `paid_on_behalf`, and
    `receivable` move cash (see `cash_movement_vnd`) but are not consumption
    expense, so they return 0 here. Plain income types
    (`salary_income`/`freelance_income`/`allowance_income`) also return 0.
    Any unsupported type still raises.
    """
    _require_positive_vnd(amount_vnd)
    _require_supported_transaction_type(transaction_type)
    if transaction_type == "expense":
        if direction != "expense":
            raise ValueError("expense transaction type requires expense direction")
        return amount_vnd
    if transaction_type == "refund":
        if direction != "income":
            raise ValueError("refund transaction type requires income direction")
        return -amount_vnd
    if transaction_type in ("debt_principal_repayment", "paid_on_behalf"):
        if direction != "expense":
            raise ValueError(f"{transaction_type!r} transaction type requires expense direction")
        return 0
    if transaction_type in ("internal_transfer", "receivable"):
        return 0
    if direction != "income":
        raise ValueError("income transaction type requires income direction")
    return 0


def _require_supported_transaction_type(transaction_type: str) -> None:
    if transaction_type not in SUPPORTED_LEDGER_TRANSACTION_TYPES:
        if transaction_type in UNSUPPORTED_LEDGER_TRANSACTION_TYPES:
            raise UnsupportedTransactionType(
                f"transaction type {transaction_type!r} is not supported by ledger semantics"
            )
        raise UnsupportedTransactionType(f"unknown transaction type {transaction_type!r}")


def _require_positive_vnd(amount_vnd: int) -> None:
    if type(amount_vnd) is not int or amount_vnd <= 0:
        raise ValueError("amount_vnd must be a positive integer")


@dataclass(frozen=True)
class CashflowSeed:
    kind: Literal["income", "expense"]
    amount_vnd: int
    due_date: date
    label: str
    recurrence: Literal["none", "monthly"] = "none"
    essential: bool = False


@dataclass(frozen=True)
class GoalSeed:
    name: str
    target_vnd: int
    funded_vnd: int
    deadline: date
    priority: int
    hard_deadline: bool = False


@dataclass(frozen=True)
class ExpenseSeed:
    category: str
    label: str
    amount_vnd: int
    day: int


@dataclass(frozen=True)
class ExtraExpenseSeed:
    month_index: int
    category: str
    label: str
    amount_vnd: int
    day: int


@dataclass(frozen=True)
class DemoProfile:
    profile_id: str
    label: str
    description: str
    balance_vnd: int
    reserve_vnd: int
    income_category: str
    income_label: str
    monthly_incomes_vnd: tuple[int, ...]
    expenses: tuple[ExpenseSeed, ...]
    extra_expenses: tuple[ExtraExpenseSeed, ...]
    cashflow_items: tuple[CashflowSeed, ...]
    goals: tuple[GoalSeed, ...]


_PROFILE_CATALOG: tuple[DemoProfile, ...] = (
    DemoProfile(
        profile_id="standard",
        label="Hồ sơ chuẩn",
        description="Giữ nguyên fixture API hiện tại; thu nhập ổn định, chi phí thiết yếu và chi tiêu linh hoạt.",
        balance_vnd=35_000_000,
        reserve_vnd=15_000_000,
        income_category="salary",
        income_label="Lương tháng",
        monthly_incomes_vnd=(20_000_000,) * HISTORY_MONTHS,
        expenses=(
            ExpenseSeed("housing", "Nhà ở", 5_000_000, 2),
            ExpenseSeed("food", "Ăn uống", 3_500_000, 10),
            ExpenseSeed("utilities", "Điện nước", 1_500_000, 18),
            ExpenseSeed("transport", "Đi lại", 1_000_000, 20),
            ExpenseSeed("family_support", "Hỗ trợ gia đình", 2_500_000, 25),
            ExpenseSeed("lifestyle", "Chi tiêu linh hoạt", 4_500_000, 27),
        ),
        extra_expenses=(),
        cashflow_items=(
            CashflowSeed("expense", 8_000_000, date(2026, 11, 29), "pre-salary essentials", essential=True),
            CashflowSeed("income", 20_000_000, date(2026, 12, 1), "salary", "monthly"),
            CashflowSeed("expense", 12_000_000, date(2026, 12, 15), "monthly essentials", "monthly", True),
        ),
        goals=(GoalSeed("demo emergency top-up", 20_000_000, 0, date(2027, 11, 28), 3),),
    ),
    DemoProfile(
        profile_id="steady_salary",
        label="Thu nhập ổn định",
        description="Lương đều theo tháng, chi phí sinh hoạt ổn định và có khoản tiết kiệm định kỳ.",
        balance_vnd=80_000_000,
        reserve_vnd=30_000_000,
        income_category="salary",
        income_label="Lương tháng",
        monthly_incomes_vnd=(25_000_000,) * HISTORY_MONTHS,
        expenses=(
            ExpenseSeed("housing", "Nhà ở", 8_000_000, 2),
            ExpenseSeed("food", "Ăn uống", 4_500_000, 10),
            ExpenseSeed("utilities", "Điện nước", 1_500_000, 18),
            ExpenseSeed("transport", "Đi lại", 1_200_000, 20),
            ExpenseSeed("family_support", "Hỗ trợ gia đình", 3_000_000, 25),
            ExpenseSeed("lifestyle", "Chi tiêu linh hoạt", 2_000_000, 27),
        ),
        extra_expenses=(),
        cashflow_items=(
            CashflowSeed("income", 25_000_000, date(2026, 12, 1), "salary", "monthly"),
            CashflowSeed("expense", 20_200_000, date(2026, 12, 15), "monthly living costs", "monthly", True),
        ),
        goals=(
            GoalSeed("Emergency fund", 50_000_000, 15_000_000, date(2027, 10, 1), 5),
            GoalSeed("Annual travel", 20_000_000, 4_000_000, date(2027, 7, 1), 2),
        ),
    ),
    DemoProfile(
        profile_id="variable_income",
        label="Thu nhập biến động",
        description="Thu nhập tự do thay đổi theo tháng, có một số khoản chi phát sinh không đều.",
        balance_vnd=32_000_000,
        reserve_vnd=15_000_000,
        income_category="freelance",
        income_label="Thu nhập công việc tự do",
        monthly_incomes_vnd=(
            12_000_000, 18_000_000, 8_000_000, 22_000_000, 11_000_000, 24_000_000,
            9_000_000, 19_000_000, 13_000_000, 21_000_000, 10_000_000, 25_000_000,
        ),
        expenses=(
            ExpenseSeed("housing", "Nhà ở", 6_000_000, 2),
            ExpenseSeed("food", "Ăn uống", 3_500_000, 10),
            ExpenseSeed("utilities", "Điện nước", 1_100_000, 18),
            ExpenseSeed("transport", "Đi lại", 1_000_000, 20),
            ExpenseSeed("family_support", "Hỗ trợ gia đình", 1_400_000, 25),
            ExpenseSeed("lifestyle", "Chi tiêu linh hoạt", 1_000_000, 27),
        ),
        extra_expenses=(
            ExtraExpenseSeed(1, "shopping", "Thiết bị làm việc", 5_000_000, 12),
            ExtraExpenseSeed(4, "medical", "Chi phí sức khỏe", 6_000_000, 14),
            ExtraExpenseSeed(8, "shopping", "Thay thiết bị", 7_000_000, 12),
            ExtraExpenseSeed(10, "medical", "Chi phí sức khỏe", 5_000_000, 14),
            ExtraExpenseSeed(11, "shopping", "Thiết bị làm việc", 4_000_000, 12),
        ),
        cashflow_items=(
            CashflowSeed("income", 16_000_000, date(2026, 12, 1), "estimated freelance income", "monthly"),
            CashflowSeed("expense", 13_000_000, date(2026, 12, 15), "regular living costs", "monthly", True),
        ),
        goals=(
            GoalSeed("Tax buffer", 20_000_000, 3_000_000, date(2027, 6, 1), 5),
            GoalSeed("Emergency fund", 30_000_000, 5_000_000, date(2027, 12, 1), 4),
        ),
    ),
    DemoProfile(
        profile_id="tight_budget",
        label="Ngân sách sát",
        description="Thu nhập tháng vừa đủ chi tiêu, quỹ dự phòng nhỏ và mục tiêu cần ưu tiên.",
        balance_vnd=18_000_000,
        reserve_vnd=5_000_000,
        income_category="allowance",
        income_label="Khoản thu hàng tháng",
        monthly_incomes_vnd=(12_000_000,) * HISTORY_MONTHS,
        expenses=(
            ExpenseSeed("housing", "Nhà ở", 4_000_000, 2),
            ExpenseSeed("food", "Ăn uống", 3_200_000, 10),
            ExpenseSeed("utilities", "Điện nước", 900_000, 18),
            ExpenseSeed("transport", "Đi lại", 800_000, 20),
            ExpenseSeed("education", "Học tập", 1_200_000, 15),
            ExpenseSeed("lifestyle", "Chi tiêu khác", 900_000, 27),
        ),
        extra_expenses=(),
        cashflow_items=(
            CashflowSeed("income", 12_000_000, date(2026, 12, 1), "monthly income", "monthly"),
            CashflowSeed("expense", 11_000_000, date(2026, 12, 15), "monthly essentials", "monthly", True),
        ),
        goals=(GoalSeed("Tuition buffer", 12_000_000, 2_000_000, date(2027, 8, 1), 5),),
    ),
)
_PROFILES_BY_ID = {profile.profile_id: profile for profile in _PROFILE_CATALOG}


def list_demo_profiles() -> list[dict[str, str]]:
    """Public, non-sensitive catalog used by the demo-start screen."""
    return [
        {
            "profile_id": item.profile_id,
            "label": item.label,
            "description": item.description,
            "basis": "synthetic",
        }
        for item in _PROFILE_CATALOG
    ]


@dataclass(frozen=True)
class DemoSeedResult:
    session_id: str
    token: str
    snapshot_id: str
    version: int
    profile_id: str
    history_start: date | None
    history_end: date | None
    transaction_count: int
    ledger_variant: str = "classic"


def seed_demo_session(
    connection: Connection,
    *,
    session_id: str,
    snapshot_id: str,
    profile_id: str = "standard",
    ledger_variant: str = "classic",
    now: datetime | None = None,
) -> DemoSeedResult:
    """Insert one synthetic demo session, snapshot, and 12-month ledger.

    Caller supplies `session_id`/`snapshot_id` (and owns the transaction)
    so profiles can be seeded deterministically without colliding with real
    identifiers minted by `POST /demo/session`. The selected profile is a
    fixed catalog entry, never a caller-supplied money payload. Returns the
    one-time plaintext token (only the hash is stored, same rule as `app.py`).
    """
    if ledger_variant not in LEDGER_VARIANTS:
        raise ValueError(f"unknown ledger variant {ledger_variant!r}")
    profile = _PROFILES_BY_ID.get(profile_id)
    if profile is None:
        raise ValueError(f"unknown demo profile {profile_id!r}")

    existing = connection.execute(
        select(sessions.c.id).where(sessions.c.id == session_id)
    ).first()
    if existing is not None:
        row = connection.execute(
            select(sessions.c.version, sessions.c.current_snapshot_id).where(
                sessions.c.id == session_id
            )
        ).one()
        dataset = connection.execute(
            select(demo_datasets).where(demo_datasets.c.session_id == session_id)
        ).first()
        return DemoSeedResult(
            session_id=session_id,
            token="",
            snapshot_id=row.current_snapshot_id or snapshot_id,
            version=row.version,
            profile_id=dataset.profile_key if dataset is not None else "standard",
            history_start=dataset.history_start if dataset is not None else None,
            history_end=dataset.history_end if dataset is not None else None,
            transaction_count=dataset.transaction_count if dataset is not None else 0,
            ledger_variant=(
                "expanded"
                if dataset is not None and dataset.seed_version == EXPANDED_SEED_VERSION
                else "classic"
            ),
        )

    moment = now or datetime.now(UTC)
    token = secrets.token_urlsafe(32)
    as_of = DEMO_AS_OF_DATE
    history_start, history_end, months = _history_window(as_of)
    transactions = _build_transactions(profile, months)
    if ledger_variant == "expanded":
        transactions.extend(_build_expanded_transactions())
    seed_version = EXPANDED_SEED_VERSION if ledger_variant == "expanded" else SEED_VERSION
    net_history_vnd = sum(
        cash_movement_vnd(
            str(row["direction"]),
            int(row["amount_vnd"]),
            str(row.get("transaction_type")
                or infer_legacy_transaction_type(str(row["direction"]), str(row["category"]))),
        )
        for row in transactions
    )
    opening_balance_vnd = profile.balance_vnd - net_history_vnd
    if opening_balance_vnd < 0:
        raise ValueError(f"demo profile {profile_id!r} produces a negative opening balance")

    connection.execute(
        sessions.insert().values(
            id=session_id,
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            version=1,
            status="active",
            created_at=moment,
            expires_at=moment + DEMO_SESSION_TTL,
        )
    )
    connection.execute(
        financial_snapshots.insert().values(
            id=snapshot_id,
            session_id=session_id,
            version=1,
            as_of_date=as_of,
            balance_vnd=profile.balance_vnd,
            reserve_vnd=profile.reserve_vnd,
        )
    )
    connection.execute(
        cashflow_items.insert(),
        [
            {
                "id": str(uuid4()),
                "snapshot_id": snapshot_id,
                "kind": item.kind,
                "amount_vnd": item.amount_vnd,
                "due_date": item.due_date,
                "recurrence": item.recurrence,
                "essential": item.essential,
                "label": item.label,
            }
            for item in profile.cashflow_items
        ],
    )
    connection.execute(
        goals.insert(),
        [
            {
                "id": str(uuid4()),
                "snapshot_id": snapshot_id,
                "name": goal.name,
                "target_vnd": goal.target_vnd,
                "funded_vnd": goal.funded_vnd,
                "deadline": goal.deadline,
                "priority": goal.priority,
                "hard_deadline": goal.hard_deadline,
            }
            for goal in profile.goals
        ],
    )

    dataset_id = str(uuid5(NAMESPACE_URL, f"fintwin:{session_id}:{profile_id}:{seed_version}"))
    connection.execute(
        demo_datasets.insert().values(
            id=dataset_id,
            session_id=session_id,
            snapshot_id=snapshot_id,
            profile_key=profile_id,
            seed_version=seed_version,
            basis="synthetic",
            as_of_date=as_of,
            history_start=history_start,
            history_end=history_end,
            opening_balance_vnd=opening_balance_vnd,
            transaction_count=len(transactions),
        )
    )
    ledger_rows = [
        {
            "id": str(
                uuid5(
                    NAMESPACE_URL,
                    f"fintwin:{session_id}:{profile_id}:{seed_version}:{row['row_key']}",
                )
            ),
            "session_id": session_id,
            "dataset_id": dataset_id,
            **{key: value for key, value in row.items() if key != "transaction_type"},
        }
        for row in transactions
    ]
    transaction_ids_by_key = {str(row["row_key"]): str(row["id"]) for row in ledger_rows}
    connection.execute(ledger_transactions.insert(), ledger_rows)
    base_semantics = []
    extended_semantics = []
    for row, original in zip(ledger_rows, transactions, strict=True):
        transaction_type = str(
            original.get("transaction_type")
            or infer_legacy_transaction_type(str(row["direction"]), str(row["category"]))
        )
        semantics_row = {"transaction_id": row["id"], "transaction_type": transaction_type}
        target = (
            extended_semantics
            if transaction_type in EXTENDED_LEDGER_TRANSACTION_TYPES
            else base_semantics
        )
        target.append(semantics_row)
    if base_semantics:
        connection.execute(ledger_transaction_semantics.insert(), base_semantics)
    if extended_semantics:
        connection.execute(ledger_extended_transaction_semantics.insert(), extended_semantics)
    seed_profile_context(
        connection,
        session_id=session_id,
        dataset_id=dataset_id,
        profile_id=profile_id,
        ledger_rows=ledger_rows,
        original_rows=transactions,
    )
    if ledger_variant == "expanded":
        _seed_expanded_relations(
            connection,
            session_id=session_id,
            dataset_id=dataset_id,
            opening_balance_vnd=opening_balance_vnd,
            transaction_ids_by_key=transaction_ids_by_key,
        )
    connection.execute(
        sessions.update()
        .where(sessions.c.id == session_id)
        .values(current_snapshot_id=snapshot_id)
    )
    return DemoSeedResult(
        session_id=session_id,
        token=token,
        snapshot_id=snapshot_id,
        version=1,
        profile_id=profile_id,
        history_start=history_start,
        history_end=history_end,
        transaction_count=len(transactions),
        ledger_variant=ledger_variant,
    )


def _build_expanded_transactions() -> list[dict[str, object]]:
    """Fixed L2.2 examples; their total signed cash movement is exactly zero."""
    return [
        {
            "transaction_date": date(2026, 10, 9),
            "direction": "expense",
            "amount_vnd": 1_000_000,
            "category": "shopping",
            "label": "Account transfer out",
            "row_key": "l22:transfer:out",
            "transaction_type": "internal_transfer",
        },
        {
            "transaction_date": date(2026, 10, 9),
            "direction": "income",
            "amount_vnd": 1_000_000,
            "category": "shopping",
            "label": "Account transfer in",
            "row_key": "l22:transfer:in",
            "transaction_type": "internal_transfer",
        },
        {
            "transaction_date": date(2026, 10, 5),
            "direction": "expense",
            "amount_vnd": 200_000,
            "category": "shopping",
            "label": "Refund example original purchase",
            "row_key": "l22:refund:original",
            "transaction_type": "expense",
        },
        {
            "transaction_date": date(2026, 10, 7),
            "direction": "income",
            "amount_vnd": 200_000,
            "category": "shopping",
            "label": "Refund example",
            "row_key": "l22:refund:refund",
            "transaction_type": "refund",
        },
        {
            "transaction_date": date(2026, 10, 11),
            "direction": "expense",
            "amount_vnd": 300_000,
            "category": "family_support",
            "label": "Paid on behalf example",
            "row_key": "l22:receivable:paid",
            "transaction_type": "paid_on_behalf",
        },
        {
            "transaction_date": date(2026, 10, 12),
            "direction": "income",
            "amount_vnd": 100_000,
            "category": "family_support",
            "label": "Partial receivable collection",
            "row_key": "l22:receivable:collection-1",
            "transaction_type": "receivable",
        },
        {
            "transaction_date": date(2026, 10, 20),
            "direction": "income",
            "amount_vnd": 200_000,
            "category": "family_support",
            "label": "Final receivable collection",
            "row_key": "l22:receivable:collection-2",
            "transaction_type": "receivable",
        },
    ]


def _seed_expanded_relations(
    connection: Connection,
    *,
    session_id: str,
    dataset_id: str,
    opening_balance_vnd: int,
    transaction_ids_by_key: dict[str, str],
) -> None:
    main_account_id = create_account(
        connection,
        session_id=session_id,
        dataset_id=dataset_id,
        account_key="main",
        opening_balance_vnd=opening_balance_vnd,
        account_id=str(uuid5(NAMESPACE_URL, f"fintwin:{dataset_id}:account:main")),
    )
    reserve_account_id = create_account(
        connection,
        session_id=session_id,
        dataset_id=dataset_id,
        account_key="reserve",
        opening_balance_vnd=0,
        account_id=str(uuid5(NAMESPACE_URL, f"fintwin:{dataset_id}:account:reserve")),
    )
    for row_key, transaction_id in transaction_ids_by_key.items():
        account_id = reserve_account_id if row_key == "l22:transfer:in" else main_account_id
        assign_transaction_account(
            connection,
            session_id=session_id,
            dataset_id=dataset_id,
            transaction_id=transaction_id,
            account_id=account_id,
        )

    pair_internal_transfer(
        connection,
        session_id=session_id,
        dataset_id=dataset_id,
        transfer_code="l22-transfer-2026-10-09-001",
        outgoing_transaction_id=transaction_ids_by_key["l22:transfer:out"],
        incoming_transaction_id=transaction_ids_by_key["l22:transfer:in"],
        source_account_id=main_account_id,
        destination_account_id=reserve_account_id,
        link_id=str(uuid5(NAMESPACE_URL, f"fintwin:{dataset_id}:transfer:l22-001")),
    )
    link_refund(
        connection,
        session_id=session_id,
        dataset_id=dataset_id,
        original_transaction_id=transaction_ids_by_key["l22:refund:original"],
        refund_transaction_id=transaction_ids_by_key["l22:refund:refund"],
        link_id=str(uuid5(NAMESPACE_URL, f"fintwin:{dataset_id}:refund:l22-001")),
    )
    receivable_id = create_receivable(
        connection,
        session_id=session_id,
        dataset_id=dataset_id,
        paid_on_behalf_transaction_id=transaction_ids_by_key["l22:receivable:paid"],
        receivable_id=str(uuid5(NAMESPACE_URL, f"fintwin:{dataset_id}:receivable:l22-001")),
    )
    for sequence in (1, 2):
        record_receivable_collection(
            connection,
            session_id=session_id,
            dataset_id=dataset_id,
            receivable_id=receivable_id,
            transaction_id=transaction_ids_by_key[f"l22:receivable:collection-{sequence}"],
            link_id=str(uuid5(NAMESPACE_URL, f"fintwin:{dataset_id}:collection:l22-{sequence}")),
        )


def _history_window(as_of: date) -> tuple[date, date, tuple[date, ...]]:
    """Return the twelve full months before `as_of`, oldest first."""
    first_month_index = as_of.year * 12 + as_of.month - 1 - HISTORY_MONTHS
    months = tuple(
        date((first_month_index + offset) // 12, (first_month_index + offset) % 12 + 1, 1)
        for offset in range(HISTORY_MONTHS)
    )
    history_start = months[0]
    history_end = as_of.replace(day=1) - timedelta(days=1)
    return history_start, history_end, months


def _build_transactions(profile: DemoProfile, months: tuple[date, ...]) -> list[dict[str, object]]:
    """Build 3–5 deterministic rows per date while preserving monthly totals.

    Income, scheduled bills, and one-off expenses keep their original dates
    and amounts. Food, transport, and lifestyle budgets are split across
    daily rows. Stable SHA-256-derived values decide row counts, category
    placement, and amount variation; Python's process-randomized `hash()` is
    never used.
    """
    rows: list[dict[str, object]] = []
    extras_by_month: dict[int, list[ExtraExpenseSeed]] = {}
    for extra in profile.extra_expenses:
        extras_by_month.setdefault(extra.month_index, []).append(extra)

    for month_index, month_start in enumerate(months):
        month_end_day = calendar.monthrange(month_start.year, month_start.month)[1]
        income_amount = profile.monthly_incomes_vnd[month_index]
        income_date = date(month_start.year, month_start.month, min(5, month_end_day))
        fixed_expenses_by_date: dict[date, list[tuple[str, str, int]]] = {}
        daily_budgets: dict[str, int] = {}
        category_labels: dict[str, str] = {}
        for expense in profile.expenses:
            category_labels[expense.category] = expense.label
            if expense.category in _DAILY_SPENDING_CATEGORIES:
                daily_budgets[expense.category] = expense.amount_vnd
            else:
                due_date = date(
                    month_start.year, month_start.month, min(expense.day, month_end_day)
                )
                fixed_expenses_by_date.setdefault(due_date, []).append(
                    (expense.category, expense.label, expense.amount_vnd)
                )
        for extra in extras_by_month.get(month_index, []):
            category_labels[extra.category] = extra.label
            due_date = date(
                month_start.year, month_start.month, min(extra.day, month_end_day)
            )
            fixed_expenses_by_date.setdefault(due_date, []).append(
                (extra.category, extra.label, extra.amount_vnd)
            )

        daily_slots_by_date: dict[date, int] = {}
        for day_number in range(1, month_end_day + 1):
            transaction_date = date(month_start.year, month_start.month, day_number)
            total_rows = _daily_transaction_count(profile.profile_id, transaction_date)
            income_rows = int(transaction_date == income_date)
            fixed_rows = len(fixed_expenses_by_date.get(transaction_date, ()))
            daily_slots = total_rows - income_rows - fixed_rows
            if daily_slots < 0:
                raise ValueError("scheduled demo rows exceed the daily ledger row target")
            daily_slots_by_date[transaction_date] = daily_slots

        category_counts = _allocate_category_counts(
            daily_budgets,
            sum(daily_slots_by_date.values()),
            profile_id=profile.profile_id,
            month_start=month_start,
        )
        category_dates = _assign_daily_categories(
            daily_slots_by_date,
            category_counts,
            profile_id=profile.profile_id,
            month_start=month_start,
        )
        category_amounts = {
            category: _split_category_amount(
                daily_budgets[category],
                count,
                profile_id=profile.profile_id,
                month_start=month_start,
                category=category,
            )
            for category, count in category_counts.items()
        }
        category_positions = {category: 0 for category in category_counts}
        rows_by_date: dict[date, list[dict[str, object]]] = {}

        for transaction_date in daily_slots_by_date:
            date_rows: list[dict[str, object]] = []
            key_counts: dict[str, int] = {}

            def add_expense(
                category: str,
                label: str,
                amount_vnd: int,
                *,
                _transaction_date: date = transaction_date,
                _key_counts: dict[str, int] = key_counts,
                _date_rows: list[dict[str, object]] = date_rows,
            ) -> None:
                ordinal = _key_counts.get(category, 0)
                _key_counts[category] = ordinal + 1
                _date_rows.append(
                    {
                        "transaction_date": _transaction_date,
                        "direction": "expense",
                        "amount_vnd": amount_vnd,
                        "category": category,
                        "label": label,
                        "row_key": (
                            f"{_transaction_date:%Y-%m-%d}:expense:{category}:{ordinal}"
                        ),
                    }
                )

            for category, label, amount_vnd in fixed_expenses_by_date.get(
                transaction_date, ()
            ):
                add_expense(category, label, amount_vnd)

            for category in category_dates[transaction_date]:
                position = category_positions[category]
                amount_vnd = category_amounts[category][position]
                category_positions[category] = position + 1
                add_expense(category, category_labels[category], amount_vnd)

            if transaction_date == income_date:
                date_rows.append(
                    {
                        "transaction_date": transaction_date,
                        "direction": "income",
                        "amount_vnd": income_amount,
                        "category": profile.income_category,
                        "label": profile.income_label,
                        "row_key": (
                            f"{transaction_date:%Y-%m-%d}:income:{profile.income_category}:0"
                        ),
                    }
                )
            rows_by_date[transaction_date] = date_rows

        rows.extend(
            row
            for transaction_date in sorted(rows_by_date)
            for row in rows_by_date[transaction_date]
        )

    return rows


def _stable_seed(*parts: str) -> int:
    """Return a process-independent integer for fixed seed inputs."""
    payload = "\x1f".join((SEED_VERSION, *parts)).encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")


def _daily_transaction_count(profile_id: str, transaction_date: date) -> int:
    """Choose 3–5 total rows for a profile/date, including any income row."""
    return 3 + _stable_seed(profile_id, transaction_date.isoformat(), "row-count") % 3


def _allocate_category_counts(
    budgets: dict[str, int],
    total_rows: int,
    *,
    profile_id: str,
    month_start: date,
) -> dict[str, int]:
    """Allocate daily-row counts by category budget using integer arithmetic."""
    categories = sorted(category for category, amount in budgets.items() if amount > 0)
    if total_rows == 0:
        return {category: 0 for category in categories}
    if not categories or total_rows < len(categories):
        raise ValueError("daily ledger rows cannot cover every positive spending category")

    total_budget = sum(budgets[category] for category in categories)
    counts = {category: 1 for category in categories}
    remaining_rows = total_rows - len(categories)
    remainders: dict[str, int] = {}
    for category in categories:
        counts[category] += (remaining_rows * budgets[category]) // total_budget
        remainders[category] = (remaining_rows * budgets[category]) % total_budget

    unallocated = total_rows - sum(counts.values())
    remainder_order = sorted(
        categories,
        key=lambda category: (
            -remainders[category],
            _stable_seed(
                profile_id,
                month_start.isoformat(),
                category,
                "category-count-remainder",
            ),
        ),
    )
    for category in remainder_order[:unallocated]:
        counts[category] += 1
    return counts


def _assign_daily_categories(
    slots_by_date: dict[date, int],
    category_counts: dict[str, int],
    *,
    profile_id: str,
    month_start: date,
) -> dict[date, list[str]]:
    """Spread category rows across dates and avoid same-category-only days."""
    total_slots = sum(slots_by_date.values())
    assigned = {category: 0 for category in category_counts}
    by_date: dict[date, list[str]] = {}
    position = 0

    for transaction_date, slot_count in slots_by_date.items():
        daily_categories: list[str] = []
        for slot_index in range(slot_count):
            available = [
                category
                for category, target_count in category_counts.items()
                if assigned[category] < target_count
            ]
            if not available:
                raise ValueError("daily category allocation ran out of ledger rows")
            distinct_today = [
                category for category in available if category not in daily_categories
            ]
            candidates = distinct_today or available
            next_position = position + 1
            category = max(
                candidates,
                key=lambda candidate: (
                    next_position * category_counts[candidate]
                    - assigned[candidate] * total_slots,
                    _stable_seed(
                        profile_id,
                        month_start.isoformat(),
                        transaction_date.isoformat(),
                        str(slot_index),
                        candidate,
                        "category-placement",
                    ),
                ),
            )
            daily_categories.append(category)
            assigned[category] += 1
            position += 1
        by_date[transaction_date] = daily_categories

    if assigned != category_counts:
        raise ValueError("daily category allocation does not match its monthly quotas")
    return by_date


def _split_category_amount(
    amount_vnd: int,
    count: int,
    *,
    profile_id: str,
    month_start: date,
    category: str,
) -> list[int]:
    """Split a category total into varied positive amounts summing exactly."""
    if count <= 0:
        if amount_vnd == 0:
            return []
        raise ValueError("a positive category budget needs at least one ledger row")
    weights = [
        80
        + _stable_seed(
            profile_id,
            month_start.isoformat(),
            category,
            str(index),
            "amount-weight",
        )
        % 41
        for index in range(count)
    ]
    total_weight = sum(weights)
    amounts = [amount_vnd * weight // total_weight for weight in weights]
    remainder = amount_vnd - sum(amounts)
    remainder_order = sorted(
        range(count),
        key=lambda index: _stable_seed(
            profile_id,
            month_start.isoformat(),
            category,
            str(index),
            "amount-remainder",
        ),
    )
    for index in remainder_order[:remainder]:
        amounts[index] += 1
    if any(amount <= 0 for amount in amounts):
        raise ValueError("daily transaction amount must remain positive")
    return amounts
