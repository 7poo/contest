"""Shared SQLAlchemy schema for SQLite local demo and PostgreSQL release storage."""

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    String,
    Table,
    UniqueConstraint,
    case,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()
json_type = JSON().with_variant(JSONB, "postgresql")

sessions = Table(
    "sessions",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("current_snapshot_id", String(36)),
    Column("version", Integer, nullable=False, server_default="1"),
    Column("status", String(16), nullable=False, server_default="active"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["id", "current_snapshot_id"],
        ["financial_snapshots.session_id", "financial_snapshots.id"],
        name="fk_sessions_current_snapshot_owner",
        use_alter=True,
        deferrable=True,
        initially="DEFERRED",
    ),
    CheckConstraint("version >= 1", name="ck_sessions_version"),
    CheckConstraint("status IN ('active', 'expired')", name="ck_sessions_status"),
)

financial_snapshots = Table(
    "financial_snapshots",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("version", Integer, nullable=False),
    Column("as_of_date", Date, nullable=False),
    Column("balance_vnd", BigInteger, nullable=False),
    Column("reserve_vnd", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("session_id", "version", name="uq_financial_snapshots_session_version"),
    UniqueConstraint("session_id", "id", name="uq_financial_snapshots_owner_id"),
    CheckConstraint("version >= 1", name="ck_financial_snapshots_version"),
    CheckConstraint("balance_vnd >= 0", name="ck_financial_snapshots_balance"),
    CheckConstraint("reserve_vnd >= 0", name="ck_financial_snapshots_reserve"),
)

cashflow_items = Table(
    "cashflow_items",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("snapshot_id", String(36), ForeignKey("financial_snapshots.id"), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("amount_vnd", BigInteger, nullable=False),
    Column("due_date", Date, nullable=False),
    Column("recurrence", String(16), nullable=False, server_default="none"),
    Column("essential", Boolean, nullable=False, server_default="false"),
    Column("label", String(100), nullable=False),
    CheckConstraint("kind IN ('income', 'expense')", name="ck_cashflow_items_kind"),
    CheckConstraint("amount_vnd > 0", name="ck_cashflow_items_amount"),
    CheckConstraint("recurrence IN ('none', 'monthly')", name="ck_cashflow_items_recurrence"),
)

goals = Table(
    "goals",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("snapshot_id", String(36), ForeignKey("financial_snapshots.id"), nullable=False),
    Column("name", String(100), nullable=False),
    Column("target_vnd", BigInteger, nullable=False),
    Column("funded_vnd", BigInteger, nullable=False),
    Column("deadline", Date, nullable=False),
    Column("priority", Integer, nullable=False),
    Column("hard_deadline", Boolean, nullable=False, server_default="false"),
    CheckConstraint("target_vnd > 0", name="ck_goals_target"),
    CheckConstraint("funded_vnd >= 0 AND funded_vnd <= target_vnd", name="ck_goals_funded"),
    CheckConstraint("priority BETWEEN 1 AND 5", name="ck_goals_priority"),
)

# Synthetic histories belong to the isolated demo session that created them.
# The dataset pins the opening balance and original snapshot so later profile
# edits cannot rewrite the historical mock ledger or its reconciliation point.
demo_datasets = Table(
    "demo_datasets",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), nullable=False, unique=True),
    Column("snapshot_id", String(36), nullable=False),
    Column("profile_key", String(32), nullable=False),
    Column("seed_version", String(32), nullable=False),
    Column("basis", String(16), nullable=False, server_default="synthetic"),
    Column("as_of_date", Date, nullable=False),
    Column("history_start", Date, nullable=False),
    Column("history_end", Date, nullable=False),
    Column("opening_balance_vnd", BigInteger, nullable=False),
    Column("transaction_count", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("session_id", "id", name="uq_demo_datasets_owner_id"),
    ForeignKeyConstraint(
        ["session_id", "snapshot_id"],
        ["financial_snapshots.session_id", "financial_snapshots.id"],
        name="fk_demo_datasets_snapshot_owner",
    ),
    CheckConstraint(
        "profile_key IN ('standard', 'steady_salary', 'variable_income', 'tight_budget')",
        name="ck_demo_datasets_profile",
    ),
    CheckConstraint("basis = 'synthetic'", name="ck_demo_datasets_basis"),
    CheckConstraint("history_start <= history_end", name="ck_demo_datasets_history_range"),
    CheckConstraint("history_end < as_of_date", name="ck_demo_datasets_before_as_of"),
    CheckConstraint("opening_balance_vnd >= 0", name="ck_demo_datasets_opening_balance"),
    CheckConstraint("transaction_count >= 0", name="ck_demo_datasets_transaction_count"),
)

ledger_transactions = Table(
    "ledger_transactions",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), nullable=False),
    Column("dataset_id", String(36), nullable=False),
    Column("row_key", String(100), nullable=False),
    Column("transaction_date", Date, nullable=False),
    Column("direction", String(8), nullable=False),
    Column("amount_vnd", BigInteger, nullable=False),
    Column("category", String(32), nullable=False),
    Column("label", String(100), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("dataset_id", "row_key", name="uq_ledger_transactions_dataset_row"),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_ledger_transactions_dataset_owner",
    ),
    CheckConstraint("direction IN ('income', 'expense')", name="ck_ledger_transactions_direction"),
    CheckConstraint("amount_vnd > 0", name="ck_ledger_transactions_amount"),
    CheckConstraint(
        "category IN ('salary', 'freelance', 'allowance', 'housing', 'food', 'utilities', "
        "'transport', 'family_support', 'education', 'lifestyle', 'medical', 'shopping')",
        name="ck_ledger_transactions_category",
    ),
)

# This is an additive semantic sidecar: old SQLite ledgers remain readable and
# can infer the simple type from direction/category when no sidecar row exists.
LEDGER_INCOME_CATEGORY_TYPES = {
    "salary": "salary_income",
    "freelance": "freelance_income",
    "allowance": "allowance_income",
}
LEDGER_EXPENSE_CATEGORIES = frozenset(
    {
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
)
SUPPORTED_LEDGER_TRANSACTION_TYPES = frozenset(
    {
        "salary_income",
        "freelance_income",
        "allowance_income",
        "expense",
        # Added by the L2.2 slice below (migration 0004): narrow, non-account
        # business types layered on the existing simple income/expense model.
        "internal_transfer",
        "refund",
        "debt_principal_repayment",
        "paid_on_behalf",
        "receivable",
    }
)
UNSUPPORTED_LEDGER_TRANSACTION_TYPES = frozenset()

EXTENDED_LEDGER_TRANSACTION_TYPES = frozenset(
    {
        "internal_transfer",
        "refund",
        "debt_principal_repayment",
        "paid_on_behalf",
        "receivable",
    }
)

ledger_transaction_semantics = Table(
    "ledger_transaction_semantics",
    metadata,
    Column(
        "transaction_id",
        String(36),
        ForeignKey("ledger_transactions.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("transaction_type", String(32), nullable=False),
    CheckConstraint(
        "transaction_type IN ('salary_income', 'freelance_income', 'allowance_income', 'expense')",
        name="ck_ledger_transaction_semantics_type",
    ),
)

# New business types use a genuinely additive sidecar. This lets old SQLite
# volumes keep their original CHECK constraint without a startup table rebuild.
ledger_extended_transaction_semantics = Table(
    "ledger_extended_transaction_semantics",
    metadata,
    Column(
        "transaction_id",
        String(36),
        ForeignKey("ledger_transactions.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("transaction_type", String(32), nullable=False),
    CheckConstraint(
        "transaction_type IN ('internal_transfer', 'refund', 'debt_principal_repayment', "
        "'paid_on_behalf', 'receivable')",
        name="ck_ledger_extended_transaction_semantics_type",
    ),
)

# The following tables are additive to the original one-row/one-cash-movement
# ledger. Account IDs are synthetic scope labels, not user-provided names.
# Link validation also checks the referenced transaction's canonical type,
# direction, date, and integer amount in `ledger.py`. Relationships use the
# existing unique `(dataset_id, row_key)` source key, so child FKs cannot cross
# dataset/session scope and old SQLite source tables need no rebuild.
ledger_accounts = Table(
    "ledger_accounts",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("dataset_id", String(36), nullable=False),
    Column("account_key", String(32), nullable=False),
    Column("opening_balance_vnd", BigInteger, nullable=False),
    UniqueConstraint("session_id", "dataset_id", "id", name="uq_ledger_accounts_scope_id"),
    UniqueConstraint("session_id", "dataset_id", "account_key", name="uq_ledger_accounts_scope_key"),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_ledger_accounts_dataset_owner",
    ),
    CheckConstraint("length(account_key) BETWEEN 1 AND 32", name="ck_ledger_accounts_key"),
    CheckConstraint("opening_balance_vnd >= 0", name="ck_ledger_accounts_opening_balance"),
)

ledger_transaction_accounts = Table(
    "ledger_transaction_accounts",
    metadata,
    Column("row_key", String(100), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("dataset_id", String(36), primary_key=True),
    Column("account_id", String(36), nullable=False),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_ledger_transaction_accounts_dataset_owner",
    ),
    ForeignKeyConstraint(
        ["dataset_id", "row_key"],
        ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
        name="fk_ledger_transaction_accounts_source_row",
    ),
    ForeignKeyConstraint(
        ["session_id", "dataset_id", "account_id"],
        ["ledger_accounts.session_id", "ledger_accounts.dataset_id", "ledger_accounts.id"],
        name="fk_ledger_transaction_accounts_account_owner",
    ),
)

ledger_transfer_pairs = Table(
    "ledger_transfer_pairs",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("dataset_id", String(36), nullable=False),
    Column("transfer_code", String(64), nullable=False),
    Column("outgoing_row_key", String(100), nullable=False),
    Column("incoming_row_key", String(100), nullable=False),
    Column("source_account_id", String(36), nullable=False),
    Column("destination_account_id", String(36), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_ledger_transfer_pairs_dataset_owner",
    ),
    ForeignKeyConstraint(
        ["dataset_id", "outgoing_row_key"],
        ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
        name="fk_ledger_transfer_pairs_outgoing_source_row",
    ),
    ForeignKeyConstraint(
        ["dataset_id", "incoming_row_key"],
        ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
        name="fk_ledger_transfer_pairs_incoming_source_row",
    ),
    ForeignKeyConstraint(
        ["session_id", "dataset_id", "source_account_id"],
        ["ledger_accounts.session_id", "ledger_accounts.dataset_id", "ledger_accounts.id"],
        name="fk_ledger_transfer_pairs_source_account_owner",
    ),
    ForeignKeyConstraint(
        ["session_id", "dataset_id", "destination_account_id"],
        ["ledger_accounts.session_id", "ledger_accounts.dataset_id", "ledger_accounts.id"],
        name="fk_ledger_transfer_pairs_destination_account_owner",
    ),
    UniqueConstraint("session_id", "transfer_code", name="uq_ledger_transfer_pairs_session_code"),
    UniqueConstraint(
        "session_id", "dataset_id", "outgoing_row_key", name="uq_ledger_transfer_pairs_outgoing"
    ),
    UniqueConstraint(
        "session_id", "dataset_id", "incoming_row_key", name="uq_ledger_transfer_pairs_incoming"
    ),
    CheckConstraint("length(transfer_code) BETWEEN 1 AND 64", name="ck_ledger_transfer_pairs_code"),
    CheckConstraint(
        "outgoing_row_key <> incoming_row_key",
        name="ck_ledger_transfer_pairs_distinct_transactions",
    ),
    CheckConstraint(
        "source_account_id <> destination_account_id",
        name="ck_ledger_transfer_pairs_distinct_accounts",
    ),
)

ledger_receivables = Table(
    "ledger_receivables",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("dataset_id", String(36), nullable=False),
    Column("paid_on_behalf_row_key", String(100), nullable=False),
    Column("amount_vnd", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    ForeignKeyConstraint(
        ["dataset_id", "paid_on_behalf_row_key"],
        ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
        name="fk_ledger_receivables_origin_source_row",
    ),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_ledger_receivables_dataset_owner",
    ),
    UniqueConstraint(
        "session_id", "dataset_id", "id", name="uq_ledger_receivables_scope_id"
    ),
    UniqueConstraint(
        "session_id", "dataset_id", "paid_on_behalf_row_key",
        name="uq_ledger_receivables_origin",
    ),
    CheckConstraint("amount_vnd > 0", name="ck_ledger_receivables_amount"),
)

ledger_receivable_collections = Table(
    "ledger_receivable_collections",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("dataset_id", String(36), nullable=False),
    Column("receivable_id", String(36), nullable=False),
    Column("row_key", String(100), nullable=False),
    Column("amount_vnd", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_ledger_receivable_collections_dataset_owner",
    ),
    ForeignKeyConstraint(
        ["dataset_id", "row_key"],
        ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
        name="fk_ledger_receivable_collections_source_row",
    ),
    ForeignKeyConstraint(
        ["session_id", "dataset_id", "receivable_id"],
        ["ledger_receivables.session_id", "ledger_receivables.dataset_id", "ledger_receivables.id"],
        name="fk_ledger_receivable_collections_receivable_owner",
    ),
    UniqueConstraint(
        "session_id", "dataset_id", "row_key",
        name="uq_ledger_receivable_collections_transaction",
    ),
    CheckConstraint("amount_vnd > 0", name="ck_ledger_receivable_collections_amount"),
)

# Structured bill allocation is an additive sidecar to a pre-existing expense
# movement. The source row remains untouched; the receivable portion and
# payer's personal share are explicit so cash_outflow is not duplicated and
# actual_expense can use the payer share. Participant/item IDs are opaque
# validated codes; this JSON must never contain names or free-text notes.
bill_split_drafts = Table(
    "bill_split_drafts",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), nullable=False),
    Column("dataset_id", String(36), nullable=False),
    Column("source_row_key", String(100), nullable=False),
    Column("base_snapshot_id", String(36), nullable=False),
    Column("base_version", Integer, nullable=False),
    Column("result_json", json_type, nullable=False),
    Column("status", String(16), nullable=False, server_default="pending"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("session_id", "id", name="uq_bill_split_drafts_owner_id"),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_bill_split_drafts_dataset_owner",
    ),
    ForeignKeyConstraint(
        ["session_id", "base_snapshot_id"],
        ["financial_snapshots.session_id", "financial_snapshots.id"],
        name="fk_bill_split_drafts_snapshot_owner",
    ),
    ForeignKeyConstraint(
        ["dataset_id", "source_row_key"],
        ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
        name="fk_bill_split_drafts_source_row",
    ),
    CheckConstraint("base_version >= 1", name="ck_bill_split_drafts_base_version"),
    CheckConstraint(
        "status IN ('pending', 'committed', 'expired')", name="ck_bill_split_drafts_status"
    ),
)

bill_split_idempotency = Table(
    "bill_split_idempotency",
    metadata,
    Column("session_id", String(36), nullable=False),
    Column("request_key", String(128), nullable=False),
    Column("bill_draft_id", String(36), nullable=False),
    Column("receipt_json", json_type, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    PrimaryKeyConstraint("session_id", "request_key", name="pk_bill_split_idempotency"),
    ForeignKeyConstraint(
        ["session_id", "bill_draft_id"],
        ["bill_split_drafts.session_id", "bill_split_drafts.id"],
        name="fk_bill_split_idempotency_draft_owner",
    ),
)

# Structured, user-entered historical transactions are stored separately from
# the immutable synthetic seed ledger. Only confirmed rows live in the entries
# table; pending rows stay in the draft's bounded structured JSON preview.
# This preserves the seed manifest's count/opening balance while letting L3/L4
# read a single actual-history overlay for confirmed corrections.
ledger_reconciliation_drafts = Table(
    "ledger_reconciliation_drafts",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), nullable=False),
    Column("dataset_id", String(36), nullable=False),
    Column("base_snapshot_id", String(36), nullable=False),
    Column("base_version", Integer, nullable=False),
    Column("transaction_date", Date, nullable=False),
    Column("result_json", json_type, nullable=False),
    Column("status", String(16), nullable=False, server_default="pending"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("session_id", "id", name="uq_ledger_reconciliation_drafts_owner_id"),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_ledger_reconciliation_drafts_dataset_owner",
    ),
    ForeignKeyConstraint(
        ["session_id", "base_snapshot_id"],
        ["financial_snapshots.session_id", "financial_snapshots.id"],
        name="fk_ledger_reconciliation_drafts_snapshot_owner",
    ),
    CheckConstraint("base_version >= 1", name="ck_ledger_reconciliation_drafts_base_version"),
    CheckConstraint(
        "status IN ('pending', 'committed', 'expired')",
        name="ck_ledger_reconciliation_drafts_status",
    ),
)

ledger_reconciliation_idempotency = Table(
    "ledger_reconciliation_idempotency",
    metadata,
    Column("session_id", String(36), nullable=False),
    Column("request_key", String(128), nullable=False),
    Column("reconciliation_draft_id", String(36), nullable=False),
    Column("receipt_json", json_type, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    PrimaryKeyConstraint(
        "session_id", "request_key", name="pk_ledger_reconciliation_idempotency"
    ),
    ForeignKeyConstraint(
        ["session_id", "reconciliation_draft_id"],
        ["ledger_reconciliation_drafts.session_id", "ledger_reconciliation_drafts.id"],
        name="fk_ledger_reconciliation_idempotency_draft_owner",
    ),
)

ledger_reconciliation_entries = Table(
    "ledger_reconciliation_entries",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), nullable=False),
    Column("dataset_id", String(36), nullable=False),
    Column("reconciliation_draft_id", String(36), nullable=False),
    Column("entry_id", String(36), nullable=False),
    Column("transaction_date", Date, nullable=False),
    Column("direction", String(8), nullable=False),
    Column("amount_vnd", BigInteger, nullable=False),
    Column("category", String(32), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint(
        "session_id", "dataset_id", "entry_id",
        name="uq_ledger_reconciliation_entries_scope_entry",
    ),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_ledger_reconciliation_entries_dataset_owner",
    ),
    ForeignKeyConstraint(
        ["session_id", "reconciliation_draft_id"],
        ["ledger_reconciliation_drafts.session_id", "ledger_reconciliation_drafts.id"],
        name="fk_ledger_reconciliation_entries_draft_owner",
    ),
    CheckConstraint("direction IN ('income', 'expense')", name="ck_ledger_reconciliation_entries_direction"),
    CheckConstraint("amount_vnd > 0", name="ck_ledger_reconciliation_entries_amount"),
    CheckConstraint(
        "(direction = 'income' AND category IN ('salary', 'freelance', 'allowance')) OR "
        "(direction = 'expense' AND category IN ('housing', 'food', 'utilities', 'transport', "
        "'family_support', 'education', 'lifestyle', 'medical', 'shopping'))",
        name="ck_ledger_reconciliation_entries_category_direction",
    ),
)

ledger_bill_splits = Table(
    "ledger_bill_splits",
    metadata,
    Column("bill_draft_id", String(36), primary_key=True),
    Column("session_id", String(36), nullable=False),
    Column("dataset_id", String(36), nullable=False),
    Column("source_row_key", String(100), nullable=False),
    Column("receivable_id", String(36), nullable=False),
    Column("total_vnd", BigInteger, nullable=False),
    Column("payer_share_vnd", BigInteger, nullable=False),
    Column("receivable_vnd", BigInteger, nullable=False),
    Column("allocations_json", json_type, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_ledger_bill_splits_dataset_owner",
    ),
    ForeignKeyConstraint(
        ["session_id", "bill_draft_id"],
        ["bill_split_drafts.session_id", "bill_split_drafts.id"],
        name="fk_ledger_bill_splits_draft_owner",
    ),
    ForeignKeyConstraint(
        ["dataset_id", "source_row_key"],
        ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
        name="fk_ledger_bill_splits_source_row",
    ),
    ForeignKeyConstraint(
        ["session_id", "dataset_id", "receivable_id"],
        ["ledger_receivables.session_id", "ledger_receivables.dataset_id", "ledger_receivables.id"],
        name="fk_ledger_bill_splits_receivable_owner",
    ),
    UniqueConstraint(
        "session_id", "dataset_id", "source_row_key", name="uq_ledger_bill_splits_source"
    ),
    UniqueConstraint(
        "session_id", "dataset_id", "receivable_id", name="uq_ledger_bill_splits_receivable"
    ),
    CheckConstraint("total_vnd > 0", name="ck_ledger_bill_splits_total"),
    CheckConstraint(
        "payer_share_vnd >= 0 AND receivable_vnd > 0 "
        "AND total_vnd = payer_share_vnd + receivable_vnd",
        name="ck_ledger_bill_splits_reconciliation",
    ),
)

ledger_refund_links = Table(
    "ledger_refund_links",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("dataset_id", String(36), nullable=False),
    Column("original_row_key", String(100), nullable=False),
    Column("refund_row_key", String(100), nullable=False),
    Column("amount_vnd", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    ForeignKeyConstraint(
        ["dataset_id", "original_row_key"],
        ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
        name="fk_ledger_refund_links_original_source_row",
    ),
    ForeignKeyConstraint(
        ["dataset_id", "refund_row_key"],
        ["ledger_transactions.dataset_id", "ledger_transactions.row_key"],
        name="fk_ledger_refund_links_refund_source_row",
    ),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_ledger_refund_links_dataset_owner",
    ),
    UniqueConstraint(
        "session_id", "dataset_id", "refund_row_key",
        name="uq_ledger_refund_links_refund_transaction",
    ),
    CheckConstraint("amount_vnd > 0", name="ck_ledger_refund_links_amount"),
    CheckConstraint(
        "original_row_key <> refund_row_key",
        name="ck_ledger_refund_links_distinct_transactions",
    ),
)


def canonical_transaction_type_expression():
    """Return canonical type with an inference fallback for pre-sidecar ledger rows.

    Queries using this expression must LEFT JOIN both semantic sidecars on
    `transaction_id == ledger_transactions.id`. Unknown legacy pairs resolve
    to NULL so callers cannot silently invent semantics for them.
    """
    legacy_income_type = case(
        LEDGER_INCOME_CATEGORY_TYPES,
        value=ledger_transactions.c.category,
        else_=None,
    )
    legacy_expense_type = case(
        (ledger_transactions.c.category.in_(LEDGER_EXPENSE_CATEGORIES), "expense"),
        else_=None,
    )
    legacy_type = case(
        (ledger_transactions.c.direction == "income", legacy_income_type),
        (ledger_transactions.c.direction == "expense", legacy_expense_type),
        else_=None,
    )
    return func.coalesce(
        ledger_transaction_semantics.c.transaction_type,
        ledger_extended_transaction_semantics.c.transaction_type,
        legacy_type,
    )

scenarios = Table(
    "scenarios",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    # snapshot_id -> financial_snapshots.id is already enforced by the composite
    # fk_scenarios_snapshot_owner below; a plain ForeignKey here would be redundant.
    Column("snapshot_id", String(36), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("assumptions_json", json_type, nullable=False),
    Column("result_json", json_type, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    ForeignKeyConstraint(
        ["session_id", "snapshot_id"],
        ["financial_snapshots.session_id", "financial_snapshots.id"],
        name="fk_scenarios_snapshot_owner",
    ),
    CheckConstraint("kind IN ('purchase', 'optimization')", name="ck_scenarios_kind"),
)

drafts = Table(
    "drafts",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    # base_snapshot_id -> financial_snapshots.id is already enforced by the
    # composite fk_drafts_snapshot_owner below; a plain ForeignKey here would
    # be redundant.
    Column("base_snapshot_id", String(36), nullable=False),
    Column("base_version", Integer, nullable=False),
    Column("kind", String(16), nullable=False),
    Column("result_json", json_type, nullable=False),
    Column("status", String(16), nullable=False, server_default="pending"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("session_id", "id", name="uq_drafts_owner_id"),
    ForeignKeyConstraint(
        ["session_id", "base_snapshot_id"],
        ["financial_snapshots.session_id", "financial_snapshots.id"],
        name="fk_drafts_snapshot_owner",
    ),
    CheckConstraint("kind IN ('profile', 'plan', 'restore')", name="ck_drafts_kind"),
    CheckConstraint("status IN ('pending', 'committed', 'expired')", name="ck_drafts_status"),
)

plans = Table(
    "plans",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    # draft_id -> drafts.id is already enforced by the composite
    # fk_plans_draft_owner below; `unique=True` is kept (that is the real
    # one-plan-per-draft invariant, not redundant), only the plain FK is
    # dropped.
    Column("draft_id", String(36), nullable=False, unique=True),
    # previous_plan_id -> plans.id is already enforced by the composite
    # fk_plans_previous_owner below (NULL trivially satisfies it since the
    # column stays nullable).
    Column("previous_plan_id", String(36)),
    Column("result_json", json_type, nullable=False),
    Column("version", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("session_id", "id", name="uq_plans_owner_id"),
    ForeignKeyConstraint(
        ["session_id", "draft_id"],
        ["drafts.session_id", "drafts.id"],
        name="fk_plans_draft_owner",
    ),
    ForeignKeyConstraint(
        ["session_id", "previous_plan_id"],
        ["plans.session_id", "plans.id"],
        name="fk_plans_previous_owner",
    ),
    CheckConstraint("version >= 1", name="ck_plans_version"),
)

# Session-owned conversation transcript and short-term context.
conversations = Table(
    "conversations", metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("state_json", json_type, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("session_id", "id", name="uq_conversations_owner_id"),
)

conversation_messages = Table(
    "conversation_messages", metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), nullable=False),
    Column("conversation_id", String(36), nullable=False),
    Column("sequence", Integer, nullable=False),
    Column("role", String(12), nullable=False),
    Column("text", String(4000), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    ForeignKeyConstraint(
        ["session_id", "conversation_id"], ["conversations.session_id", "conversations.id"],
        name="fk_conversation_messages_owner",
    ),
    CheckConstraint("role IN ('user', 'assistant')", name="ck_conversation_messages_role"),
    UniqueConstraint("conversation_id", "sequence", name="uq_conversation_message_sequence"),
)

# Server-owned, session-scoped planning workflow state. Only normalized task
# fields and current scenario references are stored here; raw user text and
# transcripts must never be copied into this table.
agent_workflows = Table(
    "agent_workflows",
    metadata,
    Column("session_id", String(36), primary_key=True),
    Column("workflow_id", String(36), nullable=False, unique=True),
    Column("snapshot_id", String(36), nullable=False),
    Column("base_version", Integer, nullable=False),
    Column("revision", Integer, nullable=False, server_default="0"),
    Column("status", String(24), nullable=False),
    Column("state_json", json_type, nullable=False),
    ForeignKeyConstraint(
        ["session_id", "snapshot_id"],
        ["financial_snapshots.session_id", "financial_snapshots.id"],
        name="fk_agent_workflows_snapshot_owner",
    ),
    ForeignKeyConstraint(
        ["session_id"], ["sessions.id"], name="fk_agent_workflows_session"
    ),
    CheckConstraint("base_version >= 1", name="ck_agent_workflows_base_version"),
    CheckConstraint("revision >= 0", name="ck_agent_workflows_revision"),
    CheckConstraint(
        "status IN ('collecting', 'comparison_ready', 'awaiting_confirmation', 'completed')",
        name="ck_agent_workflows_status",
    ),
)

idempotency = Table(
    "idempotency",
    metadata,
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("request_key", String(128), nullable=False),
    # draft_id -> drafts.id is already enforced by the composite
    # fk_idempotency_draft_owner below; a plain ForeignKey here would be
    # redundant.
    Column("draft_id", String(36), nullable=False),
    Column("receipt_json", json_type, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    PrimaryKeyConstraint("session_id", "request_key", name="pk_idempotency"),
    ForeignKeyConstraint(
        ["session_id", "draft_id"],
        ["drafts.session_id", "drafts.id"],
        name="fk_idempotency_draft_owner",
    ),
)

audit_events = Table(
    "audit_events",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("event_type", String(32), nullable=False),
    Column("request_id", String(36), nullable=False),
    Column("object_id", String(36)),
    Column("occurred_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("metadata_json", json_type, nullable=False),
)

Index("ix_financial_snapshots_session", financial_snapshots.c.session_id)
Index("ix_cashflow_items_snapshot", cashflow_items.c.snapshot_id)
Index("ix_goals_snapshot", goals.c.snapshot_id)
Index("ix_ledger_transactions_dataset_date", ledger_transactions.c.dataset_id, ledger_transactions.c.transaction_date)
Index("ix_ledger_transactions_session_date", ledger_transactions.c.session_id, ledger_transactions.c.transaction_date)
Index("ix_scenarios_session_snapshot", scenarios.c.session_id, scenarios.c.snapshot_id)
Index("ix_drafts_session_status", drafts.c.session_id, drafts.c.status)
Index("ix_plans_session_created", plans.c.session_id, plans.c.created_at)
Index("ix_audit_events_session_time", audit_events.c.session_id, audit_events.c.occurred_at)


# --- Profile context (hồ sơ v2): household, obligations, assets, protection, plans ----------
# Keyed by session, not snapshot: editing the cash/balance snapshot creates a new snapshot
# version but must not lose this context. Amounts are integer VND; rates are basis points.
PROFILE_LIVING = ("alone", "with_partner", "with_family")
PROFILE_INCOME_TYPES = ("salary", "freelance", "mixed", "allowance")
PROFILE_INCOME_STABILITY = ("stable", "variable", "irregular")
PROFILE_RISK_PREFERENCES = ("conservative", "balanced", "growth")
PROFILE_DEBT_KINDS = ("mortgage", "personal_loan", "credit_card", "installment", "student_loan")
PROFILE_ASSET_KINDS = ("savings_deposit", "gold", "securities", "real_estate", "other")
PROFILE_LIQUIDITY = ("immediate", "days", "locked")
PROFILE_INSURANCE_KINDS = ("health", "life", "accident", "vehicle", "home")
PROFILE_LIFE_EVENT_KINDS = ("home_purchase", "marriage", "child", "education", "job_change", "other")
COUNTERPARTY_KINDS = ("person", "merchant", "utility", "bank", "employer", "client", "institution")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


profile_context = Table(
    "profile_context",
    metadata,
    Column("session_id", String(36), ForeignKey("sessions.id"), primary_key=True),
    Column("basis", String(16), nullable=False, server_default="synthetic"),
    Column("adults_with_income", Integer, nullable=False),
    Column("dependent_children", Integer, nullable=False),
    Column("dependent_parents", Integer, nullable=False),
    Column("living_arrangement", String(16), nullable=False),
    Column("income_type", String(16), nullable=False),
    Column("income_stability", String(16), nullable=False),
    Column("income_sources", Integer, nullable=False),
    Column("risk_preference", String(16), nullable=False),
    CheckConstraint("adults_with_income BETWEEN 0 AND 6", name="ck_profile_context_adults"),
    CheckConstraint("dependent_children BETWEEN 0 AND 10", name="ck_profile_context_children"),
    CheckConstraint("dependent_parents BETWEEN 0 AND 6", name="ck_profile_context_parents"),
    CheckConstraint("income_sources BETWEEN 0 AND 10", name="ck_profile_context_sources"),
    CheckConstraint(_in_list("living_arrangement", PROFILE_LIVING), name="ck_profile_context_living"),
    CheckConstraint(_in_list("income_type", PROFILE_INCOME_TYPES), name="ck_profile_context_income_type"),
    CheckConstraint(
        _in_list("income_stability", PROFILE_INCOME_STABILITY), name="ck_profile_context_stability"
    ),
    CheckConstraint(_in_list("risk_preference", PROFILE_RISK_PREFERENCES), name="ck_profile_context_risk"),
)

profile_debts = Table(
    "profile_debts",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("label", String(60), nullable=False),
    Column("balance_vnd", BigInteger, nullable=False),
    Column("monthly_payment_vnd", BigInteger, nullable=False),
    Column("annual_rate_bp", Integer, nullable=False),
    Column("remaining_months", Integer),
    Column("next_due_date", Date),
    # Ledger category that already records this payment, so the actual outflow is not counted twice.
    Column("ledger_category", String(32)),
    CheckConstraint(_in_list("kind", PROFILE_DEBT_KINDS), name="ck_profile_debts_kind"),
    CheckConstraint("balance_vnd >= 0", name="ck_profile_debts_balance"),
    CheckConstraint("monthly_payment_vnd >= 0", name="ck_profile_debts_payment"),
    CheckConstraint("annual_rate_bp BETWEEN 0 AND 10000", name="ck_profile_debts_rate"),
    CheckConstraint("remaining_months IS NULL OR remaining_months > 0", name="ck_profile_debts_months"),
    Index("ix_profile_debts_session", "session_id"),
)

profile_assets = Table(
    "profile_assets",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("label", String(60), nullable=False),
    # Assets held in addition to the snapshot's balance_vnd (the payment-account balance).
    Column("value_vnd", BigInteger, nullable=False),
    Column("liquidity", String(12), nullable=False),
    Column("maturity_date", Date),
    CheckConstraint(_in_list("kind", PROFILE_ASSET_KINDS), name="ck_profile_assets_kind"),
    CheckConstraint(_in_list("liquidity", PROFILE_LIQUIDITY), name="ck_profile_assets_liquidity"),
    CheckConstraint("value_vnd >= 0", name="ck_profile_assets_value"),
    Index("ix_profile_assets_session", "session_id"),
)

profile_insurance = Table(
    "profile_insurance",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("label", String(60), nullable=False),
    Column("annual_premium_vnd", BigInteger, nullable=False),
    CheckConstraint(_in_list("kind", PROFILE_INSURANCE_KINDS), name="ck_profile_insurance_kind"),
    CheckConstraint("annual_premium_vnd >= 0", name="ck_profile_insurance_premium"),
    Index("ix_profile_insurance_session", "session_id"),
)

profile_annual_obligations = Table(
    "profile_annual_obligations",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("label", String(60), nullable=False),
    Column("amount_vnd", BigInteger, nullable=False),
    Column("due_month", Integer, nullable=False),
    Column("essential", Boolean, nullable=False),
    CheckConstraint("amount_vnd > 0", name="ck_profile_annual_obligations_amount"),
    CheckConstraint("due_month BETWEEN 1 AND 12", name="ck_profile_annual_obligations_month"),
    Index("ix_profile_annual_obligations_session", "session_id"),
)

profile_life_events = Table(
    "profile_life_events",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("label", String(60), nullable=False),
    Column("target_date", Date, nullable=False),
    Column("estimated_cost_vnd", BigInteger),
    CheckConstraint(_in_list("kind", PROFILE_LIFE_EVENT_KINDS), name="ck_profile_life_events_kind"),
    CheckConstraint(
        "estimated_cost_vnd IS NULL OR estimated_cost_vnd > 0", name="ck_profile_life_events_cost"
    ),
    Index("ix_profile_life_events_session", "session_id"),
)

# Counterparties are pseudonymous aliases ("Chu nha", "Quan com A"): never a legal name,
# account number or phone. Linked to ledger rows through a sidecar so the fact table keeps
# its grain and old data keeps working with no counterparty.
ledger_counterparties = Table(
    "ledger_counterparties",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), ForeignKey("sessions.id"), nullable=False),
    Column("dataset_id", String(36), nullable=False),
    Column("alias", String(60), nullable=False),
    Column("kind", String(16), nullable=False),
    UniqueConstraint("dataset_id", "alias", name="uq_ledger_counterparties_dataset_alias"),
    ForeignKeyConstraint(
        ["session_id", "dataset_id"],
        ["demo_datasets.session_id", "demo_datasets.id"],
        name="fk_ledger_counterparties_dataset_owner",
    ),
    CheckConstraint(_in_list("kind", COUNTERPARTY_KINDS), name="ck_ledger_counterparties_kind"),
)

ledger_transaction_counterparties = Table(
    "ledger_transaction_counterparties",
    metadata,
    Column(
        "transaction_id",
        String(36),
        ForeignKey("ledger_transactions.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "counterparty_id",
        String(36),
        ForeignKey("ledger_counterparties.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Index("ix_ledger_transaction_counterparties_counterparty", "counterparty_id"),
)

# A context edit is a draft that replaces whole sections (household, debts, assets, ...) of the
# session's profile context. The preview JSON holds the exact rows that confirmation will write.
# It pins the session's snapshot and version, so any later confirmed change makes it stale.
profile_context_drafts = Table(
    "profile_context_drafts",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id", String(36), nullable=False),
    Column("base_snapshot_id", String(36), nullable=False),
    Column("base_version", Integer, nullable=False),
    Column("result_json", json_type, nullable=False),
    Column("status", String(16), nullable=False, server_default="pending"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("session_id", "id", name="uq_profile_context_drafts_owner_id"),
    ForeignKeyConstraint(
        ["session_id", "base_snapshot_id"],
        ["financial_snapshots.session_id", "financial_snapshots.id"],
        name="fk_profile_context_drafts_snapshot_owner",
    ),
    CheckConstraint("base_version >= 1", name="ck_profile_context_drafts_base_version"),
    CheckConstraint(
        "status IN ('pending', 'committed', 'expired')", name="ck_profile_context_drafts_status"
    ),
)

profile_context_idempotency = Table(
    "profile_context_idempotency",
    metadata,
    Column("session_id", String(36), nullable=False),
    Column("request_key", String(128), nullable=False),
    Column("draft_id", String(36), nullable=False),
    Column("receipt_json", json_type, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    PrimaryKeyConstraint("session_id", "request_key", name="pk_profile_context_idempotency"),
    ForeignKeyConstraint(
        ["session_id", "draft_id"],
        ["profile_context_drafts.session_id", "profile_context_drafts.id"],
        name="fk_profile_context_idempotency_draft_owner",
    ),
)

