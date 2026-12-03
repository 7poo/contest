"""Read-only profile context: household, debts, assets, protection, plans, and risk assessment.

The stored context is declared (synthetic in the demo). Everything in ``assessment`` is derived
here from integer VND values and fixed rules; no model computes or ranks it. Rules are
heuristics v1 (see ``docs/api-contract.md``), meant to say what deserves attention, not to
give advice. No identifier (session, dataset, row, counterparty) leaves this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection

from .db_schema import (
    demo_datasets,
    profile_annual_obligations,
    profile_assets,
    profile_context,
    profile_debts,
    profile_insurance,
    profile_life_events,
)
from .semantic.counterparty import rank_counterparties
from .semantic.registry import SemanticLayerError, query_metric

HEURISTICS_VERSION = "profile_risk_v1"
ACTUAL_MONTHS = 3
STABILITY_MONTHS = 6
BASE_RESERVE_MONTHS = 3
MAX_RESERVE_MONTHS = 9
HIGH_INTEREST_BP = 1_500
DEBT_SERVICE_HIGH_BP = 4_000
DEBT_SERVICE_MEDIUM_BP = 3_000
EXPENSE_MISMATCH_BP = 1_000
LIQUID = ("immediate", "days")
_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


@dataclass(frozen=True)
class AssessmentInput:
    balance_vnd: int
    reserve_vnd: int
    declared_income_vnd: int
    declared_expense_vnd: int
    actual_income_vnd: int | None
    actual_expense_vnd: int | None
    household: dict[str, Any]
    debts: list[dict[str, Any]]
    assets: list[dict[str, Any]]
    insurance: list[dict[str, Any]]


def _round_half_up_div(numerator: int, denominator: int) -> int:
    return (numerator * 2 + denominator) // (denominator * 2)


def reserve_target_months(household: dict[str, Any]) -> int:
    months = BASE_RESERVE_MONTHS
    if household["dependent_children"] + household["dependent_parents"] > 0:
        months += 3
    if household["income_stability"] in ("variable", "irregular"):
        months += 3
    return min(months, MAX_RESERVE_MONTHS)


def assess_profile(data: AssessmentInput) -> dict[str, Any]:
    """Derive net worth, debt load, reserve adequacy and a ranked risk list."""
    expense_basis = data.actual_expense_vnd if data.actual_expense_vnd is not None else data.declared_expense_vnd
    income_basis = data.actual_income_vnd if data.actual_income_vnd is not None else data.declared_income_vnd
    total_debt = sum(item["balance_vnd"] for item in data.debts)
    monthly_debt = sum(item["monthly_payment_vnd"] for item in data.debts)
    other_assets = sum(item["value_vnd"] for item in data.assets)
    liquid_assets = data.balance_vnd + sum(
        item["value_vnd"] for item in data.assets if item["liquidity"] in LIQUID
    )
    debt_service_bp = monthly_debt * 10_000 // income_basis if income_basis > 0 else None
    target_months = reserve_target_months(data.household)
    target_vnd = target_months * expense_basis

    risks: list[dict[str, str]] = []

    def add(code: str, severity: str) -> None:
        risks.append({"code": code, "severity": severity})

    if debt_service_bp is not None:
        if debt_service_bp >= DEBT_SERVICE_HIGH_BP:
            add("high_debt_service", "high")
        elif debt_service_bp >= DEBT_SERVICE_MEDIUM_BP:
            add("high_debt_service", "medium")
    if any(item["annual_rate_bp"] >= HIGH_INTEREST_BP and item["balance_vnd"] > 0 for item in data.debts):
        add("high_interest_debt", "high")
    if expense_basis > 0 and data.reserve_vnd < target_vnd:
        add("reserve_below_target", "high" if data.reserve_vnd < expense_basis else "medium")
    kinds = {item["kind"] for item in data.insurance}
    if "health" not in kinds:
        add("no_health_insurance", "high")
    dependents = data.household["dependent_children"] + data.household["dependent_parents"]
    if dependents > 0 and "life" not in kinds:
        add("dependents_without_life_insurance", "medium")
    if data.household["income_stability"] == "irregular":
        add("irregular_income", "medium")
    elif data.household["income_stability"] == "variable":
        add("irregular_income", "low")
    risks.sort(key=lambda risk: (_SEVERITY_ORDER[risk["severity"]], risk["code"]))

    gaps: list[str] = []
    if data.actual_expense_vnd is None:
        gaps.append("no_ledger_history")
    elif data.declared_expense_vnd > 0 and (
        abs(data.actual_expense_vnd - data.declared_expense_vnd) * 10_000
        > data.declared_expense_vnd * EXPENSE_MISMATCH_BP
    ):
        gaps.append("declared_vs_actual_expense_differ")
    if data.declared_income_vnd == 0 and data.declared_expense_vnd == 0:
        gaps.append("no_recurring_items")

    return {
        "heuristics_version": HEURISTICS_VERSION,
        "net_worth_vnd": data.balance_vnd + other_assets - total_debt,
        "total_assets_vnd": data.balance_vnd + other_assets,
        "liquid_assets_vnd": liquid_assets,
        "total_debt_vnd": total_debt,
        "monthly_debt_payment_vnd": monthly_debt,
        "debt_service_ratio_bp": debt_service_bp,
        "monthly_income_basis_vnd": income_basis,
        "monthly_expense_basis_vnd": expense_basis,
        "reserve_months_covered": round(data.reserve_vnd / expense_basis, 1) if expense_basis > 0 else None,
        "liquid_months_covered": round(liquid_assets / expense_basis, 1) if expense_basis > 0 else None,
        "reserve_target_months": target_months,
        "reserve_target_vnd": target_vnd,
        "reserve_gap_vnd": max(target_vnd - data.reserve_vnd, 0),
        "risks": risks,
        "data_gaps": gaps,
    }


def _declared_monthly(profile: dict[str, Any], kind: str) -> int:
    return sum(
        item["amount_vnd"]
        for item in profile["items"]
        if item["kind"] == kind and item["recurrence"] == "monthly"
    )


def _monthly_groups(connection: Connection, session_id: str, metric: str, months: int) -> tuple[Any, ...]:
    """Per-month ledger totals of ``metric`` for the last ``months`` months of the session's history."""
    dataset = connection.execute(
        select(demo_datasets.c.history_end).where(demo_datasets.c.session_id == session_id)
    ).first()
    if dataset is None:
        return ()
    end = dataset.history_end
    month_start = end.replace(day=1)
    for _ in range(months - 1):
        month_start = (month_start - timedelta(days=1)).replace(day=1)
    try:
        result = query_metric(
            connection,
            session_id,
            metric,
            {},
            f"{month_start.isoformat()}:{end.isoformat()}",
            source="ledger",
            metric_version="v1",
            group_by="month",
        )
    except SemanticLayerError:
        return ()
    return tuple(result.groups or ()) if result.value is not None else ()


def _actual_monthly_average(
    connection: Connection, session_id: str, metric: str
) -> tuple[int | None, tuple[str, ...]]:
    groups = _monthly_groups(connection, session_id, metric, ACTUAL_MONTHS)
    if not groups:
        return None, ()
    total = sum(int(group.value) for group in groups)
    return _round_half_up_div(total, len(groups)), tuple(group.key for group in groups)


def monthly_flow_series(
    connection: Connection, session_id: str, months: int = STABILITY_MONTHS
) -> list[tuple[str, int, int]]:
    """``(month, income, expense)`` for each ledger month in the window, oldest first."""
    income = {group.key: int(group.value) for group in _monthly_groups(connection, session_id, "total_income", months)}
    expense = {
        group.key: int(group.value) for group in _monthly_groups(connection, session_id, "actual_expense", months)
    }
    return [(key, income[key], expense[key]) for key in sorted(income.keys() & expense.keys())]


def top_counterparties(
    connection: Connection,
    session_id: str,
    start: date,
    end: date,
    *,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Largest expense-direction counterparties in a period, with share of all outflow."""
    ranked = rank_counterparties(connection, session_id, start, end, direction="expense", limit=limit)
    return [
        {
            "alias": item["alias"],
            "kind": item["kind"],
            "amount_vnd": item["amount_vnd"],
            "transactions": item["transactions"],
            "share_of_outflow_bp": item["share_bp"],
        }
        for item in ranked["groups"]
    ]


def build_profile_context(
    connection: Connection,
    session_id: str,
    profile: dict[str, Any],
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Context for the authenticated session's current snapshot, or ``None`` if never seeded.

    ``overrides`` holds already-validated replacement sections shaped like this function's own
    output (see ``profile_context_edit.normalize``); it previews a draft without writing it.
    """
    context = connection.execute(
        select(profile_context).where(profile_context.c.session_id == session_id)
    ).first()
    if context is None:
        return None
    household = {
        "adults_with_income": context.adults_with_income,
        "dependent_children": context.dependent_children,
        "dependent_parents": context.dependent_parents,
        "living_arrangement": context.living_arrangement,
        "income_type": context.income_type,
        "income_stability": context.income_stability,
        "income_sources": context.income_sources,
    }
    debts = [
        {
            "kind": row.kind,
            "label": row.label,
            "balance_vnd": row.balance_vnd,
            "monthly_payment_vnd": row.monthly_payment_vnd,
            "annual_rate_bp": row.annual_rate_bp,
            "remaining_months": row.remaining_months,
            "next_due_date": row.next_due_date.isoformat() if row.next_due_date else None,
            "recorded_in_ledger_category": row.ledger_category,
        }
        for row in connection.execute(
            select(profile_debts)
            .where(profile_debts.c.session_id == session_id)
            .order_by(profile_debts.c.balance_vnd.desc(), profile_debts.c.label)
        )
    ]
    assets = [
        {
            "kind": row.kind,
            "label": row.label,
            "value_vnd": row.value_vnd,
            "liquidity": row.liquidity,
            "maturity_date": row.maturity_date.isoformat() if row.maturity_date else None,
        }
        for row in connection.execute(
            select(profile_assets)
            .where(profile_assets.c.session_id == session_id)
            .order_by(profile_assets.c.value_vnd.desc(), profile_assets.c.label)
        )
    ]
    insurance = [
        {"kind": row.kind, "label": row.label, "annual_premium_vnd": row.annual_premium_vnd}
        for row in connection.execute(
            select(profile_insurance)
            .where(profile_insurance.c.session_id == session_id)
            .order_by(profile_insurance.c.kind, profile_insurance.c.label)
        )
    ]
    obligations = [
        {
            "label": row.label,
            "amount_vnd": row.amount_vnd,
            "due_month": row.due_month,
            "essential": row.essential,
        }
        for row in connection.execute(
            select(profile_annual_obligations)
            .where(profile_annual_obligations.c.session_id == session_id)
            .order_by(profile_annual_obligations.c.due_month, profile_annual_obligations.c.label)
        )
    ]
    events = [
        {
            "kind": row.kind,
            "label": row.label,
            "target_date": row.target_date.isoformat(),
            "estimated_cost_vnd": row.estimated_cost_vnd,
        }
        for row in connection.execute(
            select(profile_life_events)
            .where(profile_life_events.c.session_id == session_id)
            .order_by(profile_life_events.c.target_date, profile_life_events.c.label)
        )
    ]
    risk_preference = context.risk_preference
    if overrides:
        household = dict(overrides.get("household", household))
        risk_preference = overrides.get("risk_preference", risk_preference)
        debts = sorted(overrides.get("debts", debts), key=lambda x: (-x["balance_vnd"], x["label"]))
        assets = sorted(overrides.get("assets", assets), key=lambda x: (-x["value_vnd"], x["label"]))
        insurance = sorted(overrides.get("insurance", insurance), key=lambda x: (x["kind"], x["label"]))
        obligations = sorted(
            overrides.get("annual_obligations", obligations), key=lambda x: (x["due_month"], x["label"])
        )
        events = sorted(overrides.get("life_events", events), key=lambda x: (x["target_date"], x["label"]))
    actual_income, basis_months = _actual_monthly_average(connection, session_id, "total_income")
    actual_expense, _ = _actual_monthly_average(connection, session_id, "actual_expense")
    assessment = assess_profile(
        AssessmentInput(
            balance_vnd=profile["balance_vnd"],
            reserve_vnd=profile["reserve_vnd"],
            declared_income_vnd=_declared_monthly(profile, "income"),
            declared_expense_vnd=_declared_monthly(profile, "expense"),
            actual_income_vnd=actual_income,
            actual_expense_vnd=actual_expense,
            household=household,
            debts=debts,
            assets=assets,
            insurance=insurance,
        )
    )
    assessment["actual_basis_months"] = list(basis_months)
    counterparties: list[dict[str, Any]] = []
    if basis_months:
        first = date.fromisoformat(basis_months[0] + "-01")
        last_start = date.fromisoformat(basis_months[-1] + "-01")
        last_end = (last_start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        counterparties = top_counterparties(connection, session_id, first, last_end)
    return {
        "snapshot_id": profile["snapshot_id"],
        "as_of": profile["as_of"],
        "basis": context.basis,
        "household": household,
        "risk_preference": risk_preference,
        "debts": debts,
        "assets": assets,
        "insurance": insurance,
        "annual_obligations": obligations,
        "life_events": events,
        "assessment": assessment,
        "top_counterparties": counterparties,
    }
