"""Synthetic profile context (household, debts, assets, protection, plans) and counterparties.

Everything here is fictional demo data keyed by the four seed profiles in ``seed.py``. Each
persona's story is chosen to agree with that persona's synthetic ledger: a loan payment that
the ledger already records names the ledger category that contains it (``ledger_category``),
so actual outflow is never counted twice. Counterparties are pseudonymous aliases only.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from uuid import uuid4

from sqlalchemy.engine import Connection

from .db_schema import (
    ledger_counterparties,
    ledger_transaction_counterparties,
    profile_annual_obligations,
    profile_assets,
    profile_context,
    profile_debts,
    profile_insurance,
    profile_life_events,
)


@dataclass(frozen=True)
class DebtSeed:
    kind: str
    label: str
    balance_vnd: int
    monthly_payment_vnd: int
    annual_rate_bp: int
    remaining_months: int | None
    next_due_date: date | None
    ledger_category: str | None


@dataclass(frozen=True)
class AssetSeed:
    kind: str
    label: str
    value_vnd: int
    liquidity: str
    maturity_date: date | None = None


@dataclass(frozen=True)
class InsuranceSeed:
    kind: str
    label: str
    annual_premium_vnd: int


@dataclass(frozen=True)
class AnnualObligationSeed:
    label: str
    amount_vnd: int
    due_month: int
    essential: bool


@dataclass(frozen=True)
class LifeEventSeed:
    kind: str
    label: str
    target_date: date
    estimated_cost_vnd: int | None


@dataclass(frozen=True)
class ContextSeed:
    adults_with_income: int
    dependent_children: int
    dependent_parents: int
    living_arrangement: str
    income_type: str
    income_stability: str
    income_sources: int
    risk_preference: str
    debts: tuple[DebtSeed, ...] = ()
    assets: tuple[AssetSeed, ...] = ()
    insurance: tuple[InsuranceSeed, ...] = ()
    annual_obligations: tuple[AnnualObligationSeed, ...] = ()
    life_events: tuple[LifeEventSeed, ...] = ()


CONTEXT_BY_PROFILE: dict[str, ContextSeed] = {
    # An: single, stable salary, no debt.
    "standard": ContextSeed(
        adults_with_income=1, dependent_children=0, dependent_parents=0,
        living_arrangement="alone", income_type="salary", income_stability="stable",
        income_sources=1, risk_preference="balanced",
        assets=(
            AssetSeed("savings_deposit", "Tiết kiệm kỳ hạn 6 tháng", 30_000_000, "locked", date(2027, 3, 1)),
            AssetSeed("securities", "Quỹ mở", 10_000_000, "days"),
        ),
        insurance=(InsuranceSeed("health", "BHYT", 1_000_000),),
        annual_obligations=(
            AnnualObligationSeed("Về quê dịp Tết", 6_000_000, 1, False),
            AnnualObligationSeed("Bảo dưỡng xe máy", 1_500_000, 6, True),
        ),
        life_events=(LifeEventSeed("education", "Khóa học nâng cao", date(2027, 9, 1), 15_000_000),),
    ),
    # Bình: partner with income, one child, mortgage paid inside the ledger's housing row.
    "steady_salary": ContextSeed(
        adults_with_income=2, dependent_children=1, dependent_parents=0,
        living_arrangement="with_partner", income_type="salary", income_stability="stable",
        income_sources=2, risk_preference="conservative",
        debts=(
            DebtSeed("mortgage", "Vay mua nhà", 760_000_000, 8_000_000, 950, 180, date(2026, 12, 2), "housing"),
        ),
        assets=(
            AssetSeed("savings_deposit", "Sổ tiết kiệm", 120_000_000, "locked", date(2027, 6, 1)),
            AssetSeed("gold", "Vàng tích trữ", 40_000_000, "days"),
            AssetSeed("real_estate", "Căn nhà đang ở (đang vay)", 1_300_000_000, "locked"),
        ),
        insurance=(
            InsuranceSeed("health", "BHYT gia đình", 2_400_000),
            InsuranceSeed("life", "Bảo hiểm nhân thọ", 9_600_000),
            InsuranceSeed("home", "Bảo hiểm nhà vay", 2_000_000),
        ),
        annual_obligations=(
            AnnualObligationSeed("Học phí con", 18_000_000, 9, True),
            AnnualObligationSeed("Về quê dịp Tết", 12_000_000, 1, False),
        ),
        life_events=(LifeEventSeed("other", "Sửa nhà", date(2027, 4, 1), 40_000_000),),
    ),
    # Chi: freelancer with irregular income, supports parents, no debt.
    "variable_income": ContextSeed(
        adults_with_income=1, dependent_children=0, dependent_parents=1,
        living_arrangement="with_family", income_type="freelance", income_stability="irregular",
        income_sources=3, risk_preference="balanced",
        assets=(
            AssetSeed("savings_deposit", "Tiết kiệm linh hoạt", 15_000_000, "days"),
            AssetSeed("gold", "Vàng", 10_000_000, "days"),
        ),
        insurance=(InsuranceSeed("health", "BHYT", 800_000),),
        annual_obligations=tuple(
            AnnualObligationSeed("Thuế tạm nộp theo quý", 3_000_000, month, True) for month in (3, 6, 9, 12)
        ),
        life_events=(LifeEventSeed("job_change", "Ký hợp đồng dài hạn", date(2027, 6, 1), None),),
    ),
    # Dũng: allowance income, credit card and student loan paid inside ledger categories.
    "tight_budget": ContextSeed(
        adults_with_income=1, dependent_children=0, dependent_parents=0,
        living_arrangement="alone", income_type="allowance", income_stability="stable",
        income_sources=1, risk_preference="conservative",
        debts=(
            DebtSeed("credit_card", "Thẻ tín dụng", 5_000_000, 500_000, 2800, None, date(2026, 12, 10), "lifestyle"),
            DebtSeed("student_loan", "Vay học phí", 24_000_000, 1_000_000, 600, 24, date(2026, 12, 5), "education"),
        ),
        assets=(AssetSeed("savings_deposit", "Tiết kiệm nhỏ", 3_000_000, "immediate"),),
        insurance=(InsuranceSeed("health", "BHYT sinh viên", 800_000),),
        annual_obligations=(AnnualObligationSeed("Học phí kỳ hè", 6_000_000, 6, True),),
        life_events=(LifeEventSeed("education", "Đóng học phí kỳ mới", date(2027, 8, 1), 12_000_000),),
    ),
}

# Fictional counterparties per ledger category: (alias, kind). A ledger row picks one by a
# stable hash of its row key, so a rebuilt demo session maps the same rows to the same aliases.
_COMMON: dict[str, tuple[tuple[str, str], ...]] = {
    "food": (
        ("Quán cơm Bà Tư", "merchant"), ("Siêu thị Mini B", "merchant"),
        ("Cà phê Góc Phố", "merchant"), ("Nhà hàng C", "merchant"),
    ),
    "utilities": (("Điện lực", "utility"), ("Cấp nước", "utility"), ("Nhà mạng Internet", "utility")),
    "transport": (("Xe công nghệ", "merchant"), ("Trạm xăng", "merchant")),
    "lifestyle": (("Rạp phim", "merchant"), ("Cửa hàng giải trí", "merchant"), ("Du lịch ngắn ngày", "merchant")),
    "shopping": (("Sàn thương mại điện tử", "merchant"), ("Cửa hàng thiết bị", "merchant")),
    "medical": (("Phòng khám", "institution"), ("Nhà thuốc", "merchant")),
    "education": (("Trường học", "institution"),),
}
_PERSONAL: dict[str, dict[str, tuple[tuple[str, str], ...]]] = {
    "standard": {
        "housing": (("Chủ nhà", "person"),),
        "family_support": (("Mẹ", "person"),),
        "salary": (("Công ty", "employer"),),
    },
    "steady_salary": {
        "housing": (("Ngân hàng cho vay nhà", "bank"),),
        "family_support": (("Bố mẹ", "person"),),
        "salary": (("Công ty", "employer"),),
    },
    "variable_income": {
        "housing": (("Chủ nhà", "person"),),
        "family_support": (("Bố mẹ", "person"),),
        "freelance": (("Khách hàng A", "client"), ("Khách hàng B", "client"), ("Khách hàng C", "client")),
    },
    "tight_budget": {
        "housing": (("Chủ nhà", "person"),),
        "allowance": (("Gia đình", "person"),),
    },
}
# Business types that are real counterparties. Transfers between the user's own accounts and
# refunds are not paid to anyone, so they stay unlinked.
_COUNTERPARTY_TYPES = frozenset({"expense", "salary_income", "freelance_income", "allowance_income"})


def counterparty_choices(profile_id: str, category: str) -> tuple[tuple[str, str], ...]:
    personal = _PERSONAL.get(profile_id, {})
    return personal.get(category) or _COMMON.get(category, ())


def _pick(profile_id: str, row_key: str, choices: tuple[tuple[str, str], ...]) -> tuple[str, str]:
    digest = hashlib.sha256(f"counterparty:{profile_id}:{row_key}".encode()).digest()
    return choices[int.from_bytes(digest[:4], "big") % len(choices)]


def seed_profile_context(
    connection: Connection,
    *,
    session_id: str,
    dataset_id: str,
    profile_id: str,
    ledger_rows: list[dict[str, object]],
    original_rows: list[dict[str, object]],
) -> None:
    """Insert the persona's context and link its ledger rows to fictional counterparties."""
    context = CONTEXT_BY_PROFILE[profile_id]
    connection.execute(
        profile_context.insert().values(
            session_id=session_id,
            basis="synthetic",
            adults_with_income=context.adults_with_income,
            dependent_children=context.dependent_children,
            dependent_parents=context.dependent_parents,
            living_arrangement=context.living_arrangement,
            income_type=context.income_type,
            income_stability=context.income_stability,
            income_sources=context.income_sources,
            risk_preference=context.risk_preference,
        )
    )
    if context.debts:
        connection.execute(
            profile_debts.insert(),
            [
                {"id": str(uuid4()), "session_id": session_id, "kind": d.kind, "label": d.label,
                 "balance_vnd": d.balance_vnd, "monthly_payment_vnd": d.monthly_payment_vnd,
                 "annual_rate_bp": d.annual_rate_bp, "remaining_months": d.remaining_months,
                 "next_due_date": d.next_due_date, "ledger_category": d.ledger_category}
                for d in context.debts
            ],
        )
    if context.assets:
        connection.execute(
            profile_assets.insert(),
            [
                {"id": str(uuid4()), "session_id": session_id, "kind": a.kind, "label": a.label,
                 "value_vnd": a.value_vnd, "liquidity": a.liquidity, "maturity_date": a.maturity_date}
                for a in context.assets
            ],
        )
    if context.insurance:
        connection.execute(
            profile_insurance.insert(),
            [
                {"id": str(uuid4()), "session_id": session_id, "kind": i.kind, "label": i.label,
                 "annual_premium_vnd": i.annual_premium_vnd}
                for i in context.insurance
            ],
        )
    if context.annual_obligations:
        connection.execute(
            profile_annual_obligations.insert(),
            [
                {"id": str(uuid4()), "session_id": session_id, "label": o.label,
                 "amount_vnd": o.amount_vnd, "due_month": o.due_month, "essential": o.essential}
                for o in context.annual_obligations
            ],
        )
    if context.life_events:
        connection.execute(
            profile_life_events.insert(),
            [
                {"id": str(uuid4()), "session_id": session_id, "kind": e.kind, "label": e.label,
                 "target_date": e.target_date, "estimated_cost_vnd": e.estimated_cost_vnd}
                for e in context.life_events
            ],
        )
    _seed_counterparties(
        connection,
        session_id=session_id,
        dataset_id=dataset_id,
        profile_id=profile_id,
        ledger_rows=ledger_rows,
        original_rows=original_rows,
    )


def _seed_counterparties(
    connection: Connection,
    *,
    session_id: str,
    dataset_id: str,
    profile_id: str,
    ledger_rows: list[dict[str, object]],
    original_rows: list[dict[str, object]],
) -> None:
    counterparty_ids: dict[str, str] = {}
    links: list[dict[str, str]] = []
    for row, original in zip(ledger_rows, original_rows, strict=True):
        transaction_type = original.get("transaction_type")
        if transaction_type is not None and transaction_type not in _COUNTERPARTY_TYPES:
            continue
        choices = counterparty_choices(profile_id, str(row["category"]))
        if not choices:
            continue
        alias, kind = _pick(profile_id, str(row["row_key"]), choices)
        if alias not in counterparty_ids:
            counterparty_ids[alias] = str(uuid4())
            connection.execute(
                ledger_counterparties.insert().values(
                    id=counterparty_ids[alias],
                    session_id=session_id,
                    dataset_id=dataset_id,
                    alias=alias,
                    kind=kind,
                )
            )
        links.append({"transaction_id": str(row["id"]), "counterparty_id": counterparty_ids[alias]})
    if links:
        connection.execute(ledger_transaction_counterparties.insert(), links)
