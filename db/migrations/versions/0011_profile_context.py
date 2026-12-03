"""Add household/obligation/asset/protection context and pseudonymous ledger counterparties."""

import sqlalchemy as sa
from alembic import op

revision = "0011_profile_context"
down_revision = "0010_conversations"
branch_labels = None
depends_on = None


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    op.create_table(
        "profile_context",
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), primary_key=True),
        sa.Column("basis", sa.String(16), nullable=False, server_default="synthetic"),
        sa.Column("adults_with_income", sa.Integer(), nullable=False),
        sa.Column("dependent_children", sa.Integer(), nullable=False),
        sa.Column("dependent_parents", sa.Integer(), nullable=False),
        sa.Column("living_arrangement", sa.String(16), nullable=False),
        sa.Column("income_type", sa.String(16), nullable=False),
        sa.Column("income_stability", sa.String(16), nullable=False),
        sa.Column("income_sources", sa.Integer(), nullable=False),
        sa.Column("risk_preference", sa.String(16), nullable=False),
        sa.CheckConstraint("adults_with_income BETWEEN 0 AND 6", name="ck_profile_context_adults"),
        sa.CheckConstraint("dependent_children BETWEEN 0 AND 10", name="ck_profile_context_children"),
        sa.CheckConstraint("dependent_parents BETWEEN 0 AND 6", name="ck_profile_context_parents"),
        sa.CheckConstraint("income_sources BETWEEN 0 AND 10", name="ck_profile_context_sources"),
        sa.CheckConstraint(
            _in("living_arrangement", ("alone", "with_partner", "with_family")),
            name="ck_profile_context_living",
        ),
        sa.CheckConstraint(
            _in("income_type", ("salary", "freelance", "mixed", "allowance")),
            name="ck_profile_context_income_type",
        ),
        sa.CheckConstraint(
            _in("income_stability", ("stable", "variable", "irregular")),
            name="ck_profile_context_stability",
        ),
        sa.CheckConstraint(
            _in("risk_preference", ("conservative", "balanced", "growth")),
            name="ck_profile_context_risk",
        ),
    )
    op.create_table(
        "profile_debts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("label", sa.String(60), nullable=False),
        sa.Column("balance_vnd", sa.BigInteger(), nullable=False),
        sa.Column("monthly_payment_vnd", sa.BigInteger(), nullable=False),
        sa.Column("annual_rate_bp", sa.Integer(), nullable=False),
        sa.Column("remaining_months", sa.Integer()),
        sa.Column("next_due_date", sa.Date()),
        sa.Column("ledger_category", sa.String(32)),
        sa.CheckConstraint(
            _in("kind", ("mortgage", "personal_loan", "credit_card", "installment", "student_loan")),
            name="ck_profile_debts_kind",
        ),
        sa.CheckConstraint("balance_vnd >= 0", name="ck_profile_debts_balance"),
        sa.CheckConstraint("monthly_payment_vnd >= 0", name="ck_profile_debts_payment"),
        sa.CheckConstraint("annual_rate_bp BETWEEN 0 AND 10000", name="ck_profile_debts_rate"),
        sa.CheckConstraint(
            "remaining_months IS NULL OR remaining_months > 0", name="ck_profile_debts_months"
        ),
    )
    op.create_index("ix_profile_debts_session", "profile_debts", ["session_id"])
    op.create_table(
        "profile_assets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("label", sa.String(60), nullable=False),
        sa.Column("value_vnd", sa.BigInteger(), nullable=False),
        sa.Column("liquidity", sa.String(12), nullable=False),
        sa.Column("maturity_date", sa.Date()),
        sa.CheckConstraint(
            _in("kind", ("savings_deposit", "gold", "securities", "real_estate", "other")),
            name="ck_profile_assets_kind",
        ),
        sa.CheckConstraint(
            _in("liquidity", ("immediate", "days", "locked")), name="ck_profile_assets_liquidity"
        ),
        sa.CheckConstraint("value_vnd >= 0", name="ck_profile_assets_value"),
    )
    op.create_index("ix_profile_assets_session", "profile_assets", ["session_id"])
    op.create_table(
        "profile_insurance",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("label", sa.String(60), nullable=False),
        sa.Column("annual_premium_vnd", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            _in("kind", ("health", "life", "accident", "vehicle", "home")),
            name="ck_profile_insurance_kind",
        ),
        sa.CheckConstraint("annual_premium_vnd >= 0", name="ck_profile_insurance_premium"),
    )
    op.create_index("ix_profile_insurance_session", "profile_insurance", ["session_id"])
    op.create_table(
        "profile_annual_obligations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("label", sa.String(60), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("due_month", sa.Integer(), nullable=False),
        sa.Column("essential", sa.Boolean(), nullable=False),
        sa.CheckConstraint("amount_vnd > 0", name="ck_profile_annual_obligations_amount"),
        sa.CheckConstraint("due_month BETWEEN 1 AND 12", name="ck_profile_annual_obligations_month"),
    )
    op.create_index(
        "ix_profile_annual_obligations_session", "profile_annual_obligations", ["session_id"]
    )
    op.create_table(
        "profile_life_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("label", sa.String(60), nullable=False),
        sa.Column("target_date", sa.Date(), nullable=False),
        sa.Column("estimated_cost_vnd", sa.BigInteger()),
        sa.CheckConstraint(
            _in("kind", ("home_purchase", "marriage", "child", "education", "job_change", "other")),
            name="ck_profile_life_events_kind",
        ),
        sa.CheckConstraint(
            "estimated_cost_vnd IS NULL OR estimated_cost_vnd > 0", name="ck_profile_life_events_cost"
        ),
    )
    op.create_index("ix_profile_life_events_session", "profile_life_events", ["session_id"])
    op.create_table(
        "ledger_counterparties",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("sessions.id"), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("alias", sa.String(60), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.UniqueConstraint("dataset_id", "alias", name="uq_ledger_counterparties_dataset_alias"),
        sa.ForeignKeyConstraint(
            ["session_id", "dataset_id"],
            ["demo_datasets.session_id", "demo_datasets.id"],
            name="fk_ledger_counterparties_dataset_owner",
        ),
        sa.CheckConstraint(
            _in("kind", ("person", "merchant", "utility", "bank", "employer", "client", "institution")),
            name="ck_ledger_counterparties_kind",
        ),
    )
    op.create_table(
        "ledger_transaction_counterparties",
        sa.Column(
            "transaction_id",
            sa.String(36),
            sa.ForeignKey("ledger_transactions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "counterparty_id",
            sa.String(36),
            sa.ForeignKey("ledger_counterparties.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_ledger_transaction_counterparties_counterparty",
        "ledger_transaction_counterparties",
        ["counterparty_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ledger_transaction_counterparties_counterparty",
        table_name="ledger_transaction_counterparties",
    )
    op.drop_table("ledger_transaction_counterparties")
    op.drop_table("ledger_counterparties")
    for table, index in (
        ("profile_life_events", "ix_profile_life_events_session"),
        ("profile_annual_obligations", "ix_profile_annual_obligations_session"),
        ("profile_insurance", "ix_profile_insurance_session"),
        ("profile_assets", "ix_profile_assets_session"),
        ("profile_debts", "ix_profile_debts_session"),
    ):
        op.drop_index(index, table_name=table)
        op.drop_table(table)
    op.drop_table("profile_context")
