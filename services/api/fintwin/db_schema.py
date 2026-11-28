"""PostgreSQL release schema. The current SQLite API remains active during migration."""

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
Index("ix_scenarios_session_snapshot", scenarios.c.session_id, scenarios.c.snapshot_id)
Index("ix_drafts_session_status", drafts.c.session_id, drafts.c.status)
Index("ix_plans_session_created", plans.c.session_id, plans.c.created_at)
Index("ix_audit_events_session_time", audit_events.c.session_id, audit_events.c.occurred_at)
