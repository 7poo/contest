"""Validated, whole-section edits of the profile context (draft -> confirm).

A request names the sections it replaces; a section it leaves out is untouched. Everything
here is untrusted input: sizes are bounded, enums come from the schema, and a label is plain
display text (no control characters). ``normalize`` returns the exact rows the confirmation will
write, shaped like ``GET /profile/context``, so the preview, the stored draft and the commit can
never disagree. No session or row identifier is accepted or returned.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import delete, insert, update
from sqlalchemy.engine import Connection

from .db_schema import (
    PROFILE_ASSET_KINDS,
    PROFILE_DEBT_KINDS,
    PROFILE_INCOME_STABILITY,
    PROFILE_INCOME_TYPES,
    PROFILE_INSURANCE_KINDS,
    PROFILE_LIFE_EVENT_KINDS,
    PROFILE_LIQUIDITY,
    PROFILE_LIVING,
    PROFILE_RISK_PREFERENCES,
    profile_annual_obligations,
    profile_assets,
    profile_context,
    profile_debts,
    profile_insurance,
    profile_life_events,
)
from .semantic.registry import _LEDGER_CATEGORIES

MAX_VND = 100_000_000_000_000  # one hundred trillion: a bound, not a plausible balance
MAX_HORIZON_DAYS = 365 * 30
SECTIONS = ("household", "debts", "assets", "insurance", "annual_obligations", "life_events")

Living = Literal[PROFILE_LIVING]  # type: ignore[valid-type]
IncomeType = Literal[PROFILE_INCOME_TYPES]  # type: ignore[valid-type]
Stability = Literal[PROFILE_INCOME_STABILITY]  # type: ignore[valid-type]
RiskPreference = Literal[PROFILE_RISK_PREFERENCES]  # type: ignore[valid-type]
DebtKind = Literal[PROFILE_DEBT_KINDS]  # type: ignore[valid-type]
AssetKind = Literal[PROFILE_ASSET_KINDS]  # type: ignore[valid-type]
Liquidity = Literal[PROFILE_LIQUIDITY]  # type: ignore[valid-type]
InsuranceKind = Literal[PROFILE_INSURANCE_KINDS]  # type: ignore[valid-type]
LifeEventKind = Literal[PROFILE_LIFE_EVENT_KINDS]  # type: ignore[valid-type]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _label(value: str) -> str:
    if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("label must be plain printable text")
    return value


Label = Annotated[str, Field(min_length=1, max_length=60), AfterValidator(_label)]


class HouseholdIn(_Strict):
    adults_with_income: int = Field(ge=0, le=6, strict=True)
    dependent_children: int = Field(ge=0, le=10, strict=True)
    dependent_parents: int = Field(ge=0, le=6, strict=True)
    living_arrangement: Living
    income_type: IncomeType
    income_stability: Stability
    income_sources: int = Field(ge=0, le=10, strict=True)


class DebtIn(_Strict):
    kind: DebtKind
    label: Label
    balance_vnd: int = Field(ge=0, le=MAX_VND, strict=True)
    monthly_payment_vnd: int = Field(ge=0, le=MAX_VND, strict=True)
    annual_rate_bp: int = Field(ge=0, le=10_000, strict=True)
    remaining_months: int | None = Field(default=None, ge=1, le=600, strict=True)
    next_due_date: date | None = None
    recorded_in_ledger_category: str | None = Field(default=None, max_length=32)

    @field_validator("recorded_in_ledger_category")
    @classmethod
    def _known_category(cls, value: str | None) -> str | None:
        if value is not None and value not in _LEDGER_CATEGORIES:
            raise ValueError("recorded_in_ledger_category must be a ledger category")
        return value

    @model_validator(mode="after")
    def _payment_needs_a_balance(self) -> DebtIn:
        if self.monthly_payment_vnd > self.balance_vnd:
            raise ValueError("monthly_payment_vnd cannot exceed balance_vnd")
        return self


class AssetIn(_Strict):
    kind: AssetKind
    label: Label
    value_vnd: int = Field(ge=0, le=MAX_VND, strict=True)
    liquidity: Liquidity
    maturity_date: date | None = None


class InsuranceIn(_Strict):
    kind: InsuranceKind
    label: Label
    annual_premium_vnd: int = Field(ge=0, le=MAX_VND, strict=True)


class AnnualObligationIn(_Strict):
    label: Label
    amount_vnd: int = Field(gt=0, le=MAX_VND, strict=True)
    due_month: int = Field(ge=1, le=12, strict=True)
    essential: Annotated[bool, Field(strict=True)]


class LifeEventIn(_Strict):
    kind: LifeEventKind
    label: Label
    target_date: date
    estimated_cost_vnd: int | None = Field(default=None, gt=0, le=MAX_VND, strict=True)


class ProfileContextDraftRequest(_Strict):
    """Sections to replace. A listed section is replaced whole; an omitted one is kept."""

    base_snapshot_id: str = Field(min_length=1, max_length=36)
    base_version: int = Field(ge=1, strict=True)
    household: HouseholdIn | None = None
    risk_preference: RiskPreference | None = None
    debts: list[DebtIn] | None = Field(default=None, max_length=10)
    assets: list[AssetIn] | None = Field(default=None, max_length=20)
    insurance: list[InsuranceIn] | None = Field(default=None, max_length=10)
    annual_obligations: list[AnnualObligationIn] | None = Field(default=None, max_length=20)
    life_events: list[LifeEventIn] | None = Field(default=None, max_length=10)

    @model_validator(mode="after")
    def _at_least_one_section(self) -> ProfileContextDraftRequest:
        if not self.sections():
            raise ValueError("name at least one section to replace")
        return self

    def sections(self) -> tuple[str, ...]:
        named = [name for name in SECTIONS if getattr(self, name) is not None]
        if self.risk_preference is not None:
            named.append("risk_preference")
        return tuple(named)

    def check_dates(self, as_of: date) -> None:
        """Dates must sit in a bounded window around the profile date."""
        low, high = as_of.toordinal() - MAX_HORIZON_DAYS, as_of.toordinal() + MAX_HORIZON_DAYS
        dates = [debt.next_due_date for debt in self.debts or ()]
        dates += [asset.maturity_date for asset in self.assets or ()]
        dates += [event.target_date for event in self.life_events or ()]
        if any(day is not None and not low <= day.toordinal() <= high for day in dates):
            raise ValueError("a date is too far from the profile date")


def normalize(request: ProfileContextDraftRequest) -> dict[str, Any]:
    """Rows that confirmation will write, shaped like ``GET /profile/context`` (JSON-safe)."""
    out: dict[str, Any] = {}
    if request.household is not None:
        out["household"] = request.household.model_dump()
    if request.risk_preference is not None:
        out["risk_preference"] = request.risk_preference
    if request.debts is not None:
        out["debts"] = [
            {
                "kind": item.kind,
                "label": item.label,
                "balance_vnd": item.balance_vnd,
                "monthly_payment_vnd": item.monthly_payment_vnd,
                "annual_rate_bp": item.annual_rate_bp,
                "remaining_months": item.remaining_months,
                "next_due_date": item.next_due_date.isoformat() if item.next_due_date else None,
                "recorded_in_ledger_category": item.recorded_in_ledger_category,
            }
            for item in request.debts
        ]
    if request.assets is not None:
        out["assets"] = [
            {
                "kind": item.kind,
                "label": item.label,
                "value_vnd": item.value_vnd,
                "liquidity": item.liquidity,
                "maturity_date": item.maturity_date.isoformat() if item.maturity_date else None,
            }
            for item in request.assets
        ]
    if request.insurance is not None:
        out["insurance"] = [item.model_dump() for item in request.insurance]
    if request.annual_obligations is not None:
        out["annual_obligations"] = [item.model_dump() for item in request.annual_obligations]
    if request.life_events is not None:
        out["life_events"] = [
            {
                "kind": item.kind,
                "label": item.label,
                "target_date": item.target_date.isoformat(),
                "estimated_cost_vnd": item.estimated_cost_vnd,
            }
            for item in request.life_events
        ]
    return out


def apply_sections(connection: Connection, session_id: str, sections: dict[str, Any]) -> list[str]:
    """Replace the named sections for the session. Caller owns the transaction."""
    replaced: list[str] = []
    household = sections.get("household")
    risk = sections.get("risk_preference")
    if household is not None or risk is not None:
        values = dict(household or {})
        if risk is not None:
            values["risk_preference"] = risk
        updated = connection.execute(
            update(profile_context).where(profile_context.c.session_id == session_id).values(**values)
        )
        if updated.rowcount != 1:
            raise LookupError("profile context not found")
        if household is not None:
            replaced.append("household")
        if risk is not None:
            replaced.append("risk_preference")
    tables = {
        "debts": (profile_debts, _debt_row),
        "assets": (profile_assets, _asset_row),
        "insurance": (profile_insurance, _insurance_row),
        "annual_obligations": (profile_annual_obligations, _obligation_row),
        "life_events": (profile_life_events, _event_row),
    }
    for name, (table, make_row) in tables.items():
        items = sections.get(name)
        if items is None:
            continue
        connection.execute(delete(table).where(table.c.session_id == session_id))
        if items:
            connection.execute(
                insert(table), [{"id": str(uuid4()), "session_id": session_id, **make_row(i)} for i in items]
            )
        replaced.append(name)
    return replaced


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _debt_row(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": item["kind"],
        "label": item["label"],
        "balance_vnd": item["balance_vnd"],
        "monthly_payment_vnd": item["monthly_payment_vnd"],
        "annual_rate_bp": item["annual_rate_bp"],
        "remaining_months": item["remaining_months"],
        "next_due_date": _day(item["next_due_date"]),
        "ledger_category": item["recorded_in_ledger_category"],
    }


def _asset_row(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": item["kind"],
        "label": item["label"],
        "value_vnd": item["value_vnd"],
        "liquidity": item["liquidity"],
        "maturity_date": _day(item["maturity_date"]),
    }


def _insurance_row(item: dict[str, Any]) -> dict[str, Any]:
    return {"kind": item["kind"], "label": item["label"], "annual_premium_vnd": item["annual_premium_vnd"]}


def _obligation_row(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "label": item["label"],
        "amount_vnd": item["amount_vnd"],
        "due_month": item["due_month"],
        "essential": item["essential"],
    }


def _event_row(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": item["kind"],
        "label": item["label"],
        "target_date": _day(item["target_date"]),
        "estimated_cost_vnd": item["estimated_cost_vnd"],
    }
