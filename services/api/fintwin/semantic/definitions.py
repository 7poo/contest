"""Declarative ledger metric and dimension definitions: the single source of truth (AC6).

Everything the semantic compiler computes, validates and tells a model about is declared here:

- A *base metric* is a **contribution table**: an ordered list of rules keyed by the canonical
  ``transaction_type`` (and, where the business rule is about cash direction, ``direction``).
  The first rule a row satisfies decides its signed contribution in integer VND; a row that
  satisfies no rule contributes 0. The compiler turns each table into ``SUM(CASE ...)``.
- A *derived metric* is a formula over base metrics, evaluated after aggregation with ``Decimal``.
- A *dimension* names a grouping key the compiler can build on every supported database.
- Labels are Vietnamese and feed fact labels and the planner catalog, so the text a model reads
  and the arithmetic the server runs come from the same objects.

These tables mirror ``ledger_policy.py`` and ``registry._compute_ledger`` number for number; the
parity tests in ``tests/test_semantic_compiler_parity.py`` are what keep them honest.

Counterparty is deliberately not a dimension: the ledger has no counterparty column. Aliases live
in a sidecar and only for seed rows, so a grouped sum would silently drop reconciliation rows and
bill-split adjustments. Counterparty ranking stays on ``operation="top_counterparties"``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal
from typing import Any, Literal

from ..db_schema import SUPPORTED_LEDGER_TRANSACTION_TYPES
from .ledger_policy import RECOGNIZED_INCOME_TYPES
from .registry import _LEDGER_CATEGORIES

MAX_METRICS = 3
MAX_DIMENSIONS = 2
MAX_LIMIT = 20
MAX_RANGE_MONTHS = 24
MAX_RELATIVE_MONTHS = 12
RELATIVE_PERIODS = ("current_month", "previous_month", "last_complete_months")
DIRECTIONS = ("income", "expense")
UNKNOWN_TRANSACTION_TYPE = "unknown"  # a legacy row whose type cannot be inferred
RATIO_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)

Unit = Literal["vnd", "ratio"]


@dataclass(frozen=True)
class ContributionRule:
    """One row-level rule of a base metric.

    A row matches when every given condition holds. ``sign`` multiplies the row amount;
    ``deduct_bill_receivable`` subtracts the confirmed bill-split receivable first, so a split
    bill counts only the payer's share (and never goes below the payer share).
    """

    sign: int = 1
    direction: str | None = None
    transaction_types: frozenset[str] | None = None
    exclude_transaction_types: frozenset[str] = frozenset()
    deduct_bill_receivable: bool = False


@dataclass(frozen=True)
class DerivedFormula:
    requires: tuple[str, ...]
    compute: Callable[[Mapping[str, int]], Decimal | None]
    text_vi: str


@dataclass(frozen=True)
class MetricDefinition:
    name: str
    label_vi: str
    unit: Unit
    description_vi: str
    dimensions: tuple[str, ...]
    filters: tuple[str, ...]
    rules: tuple[ContributionRule, ...] = ()
    derived: DerivedFormula | None = None


@dataclass(frozen=True)
class DimensionDefinition:
    name: str
    label_vi: str
    description_vi: str
    key_format: str


def _savings_rate(values: Mapping[str, int]) -> Decimal | None:
    """``(income - expense) / income``; undefined (None) without income; may be negative."""
    income = values["total_income"]
    if income == 0:
        return None
    return RATIO_CONTEXT.divide(Decimal(income - values["actual_expense"]), Decimal(income))


_INTERNAL = frozenset({"internal_transfer"})

METRICS: dict[str, MetricDefinition] = {
    "total_income": MetricDefinition(
        name="total_income",
        label_vi="tổng thu nhập",
        unit="vnd",
        description_vi=(
            "thu nhập được ghi nhận: chỉ lương, thu nhập tự do, trợ cấp; "
            "hoàn tiền và khoản thu lại tiền chi hộ không phải thu nhập"
        ),
        dimensions=("month", "date", "category", "transaction_type"),
        filters=("category", "transaction_type"),
        rules=(ContributionRule(transaction_types=frozenset(RECOGNIZED_INCOME_TYPES)),),
    ),
    "actual_expense": MetricDefinition(
        name="actual_expense",
        label_vi="tổng chi tiêu thực tế",
        unit="vnd",
        description_vi=(
            "chi tiêu tiêu dùng ròng: cộng giao dịch chi tiêu, trừ hoàn tiền, trừ phần phải thu "
            "từ hoá đơn đã chia; không tính chuyển khoản nội bộ, trả nợ gốc, chi hộ"
        ),
        dimensions=("month", "date", "category", "transaction_type"),
        filters=("category", "transaction_type"),
        rules=(
            ContributionRule(transaction_types=frozenset({"expense"}), deduct_bill_receivable=True),
            ContributionRule(sign=-1, transaction_types=frozenset({"refund"})),
        ),
    ),
    "cash_outflow": MetricDefinition(
        name="cash_outflow",
        label_vi="tổng tiền ra",
        unit="vnd",
        description_vi=(
            "tiền thực sự ra khỏi tài khoản: mọi dòng chi trừ chuyển khoản nội bộ "
            "(gồm trả nợ gốc, chi hộ, đủ số tiền hoá đơn đã chia); hoàn tiền không làm giảm"
        ),
        dimensions=("month", "date", "category", "transaction_type"),
        filters=("category", "transaction_type"),
        rules=(ContributionRule(direction="expense", exclude_transaction_types=_INTERNAL),),
    ),
    "net_cashflow": MetricDefinition(
        name="net_cashflow",
        label_vi="dòng tiền ròng (thu trừ chi)",
        unit="vnd",
        description_vi=(
            "mọi dòng thu trừ mọi dòng chi theo chiều tiền, bỏ chuyển khoản nội bộ; có thể âm"
        ),
        dimensions=("month", "date", "category", "direction", "transaction_type"),
        filters=("category", "direction", "transaction_type"),
        rules=(
            ContributionRule(direction="income", exclude_transaction_types=_INTERNAL),
            ContributionRule(sign=-1, direction="expense", exclude_transaction_types=_INTERNAL),
        ),
    ),
    "savings_rate": MetricDefinition(
        name="savings_rate",
        label_vi="tỷ lệ tiết kiệm",
        unit="ratio",
        description_vi=(
            "(thu nhập - chi tiêu thực tế) / thu nhập; có thể âm; không xác định khi kỳ không có thu nhập"
        ),
        dimensions=("month",),
        filters=(),
        derived=DerivedFormula(
            requires=("total_income", "actual_expense"),
            compute=_savings_rate,
            text_vi="(total_income - actual_expense) / total_income",
        ),
    ),
}

DIMENSIONS: dict[str, DimensionDefinition] = {
    "month": DimensionDefinition("month", "tháng", "tháng dương lịch của ngày giao dịch", "YYYY-MM"),
    "date": DimensionDefinition("date", "ngày", "ngày giao dịch", "YYYY-MM-DD"),
    "category": DimensionDefinition("category", "danh mục", "danh mục đã chuẩn hoá của sổ giao dịch", "mã danh mục"),
    "direction": DimensionDefinition("direction", "chiều tiền", "income là tiền vào, expense là tiền ra", "income|expense"),
    "transaction_type": DimensionDefinition(
        "transaction_type", "loại giao dịch", "loại nghiệp vụ chuẩn của giao dịch", "mã loại"
    ),
}

METRIC_NAMES = tuple(METRICS)
DIMENSION_NAMES = tuple(DIMENSIONS)
FILTER_NAMES = ("category", "direction", "transaction_type")
CATEGORY_CODES = tuple(sorted(_LEDGER_CATEGORIES))
TRANSACTION_TYPE_CODES = tuple(sorted(SUPPORTED_LEDGER_TRANSACTION_TYPES))

DIRECTION_LABELS_VI = {"income": "thu", "expense": "chi"}
TRANSACTION_TYPE_LABELS_VI = {
    "salary_income": "lương",
    "freelance_income": "thu nhập tự do",
    "allowance_income": "trợ cấp",
    "expense": "chi tiêu",
    "internal_transfer": "chuyển khoản nội bộ",
    "refund": "hoàn tiền",
    "debt_principal_repayment": "trả nợ gốc",
    "paid_on_behalf": "chi hộ",
    "receivable": "thu lại tiền chi hộ",
    UNKNOWN_TRANSACTION_TYPE: "chưa phân loại",
}


def base_metrics_needed(names: tuple[str, ...]) -> tuple[str, ...]:
    """Base metrics to aggregate for ``names``, in first-use order (derived ones expand)."""
    needed: list[str] = []
    for name in names:
        definition = METRICS[name]
        for base in definition.derived.requires if definition.derived else (name,):
            if base not in needed:
                needed.append(base)
    return tuple(needed)


def _rule_text(rule: ContributionRule) -> str:
    subject = (
        "mọi dòng thu" if rule.direction == "income" else "mọi dòng chi"
    ) if rule.direction else ", ".join(sorted(rule.transaction_types or ()))
    text = f"{'+' if rule.sign > 0 else '-'} {subject}"
    if rule.exclude_transaction_types:
        text += f" (bỏ {', '.join(sorted(rule.exclude_transaction_types))})"
    if rule.deduct_bill_receivable:
        text += " (trừ phần phải thu từ chia bill)"
    return text


def structured_catalog() -> dict[str, Any]:
    """JSON-ready vocabulary of the structured query, generated from the definitions above."""
    return {
        "limits": {
            "metrics": [1, MAX_METRICS],
            "dimensions": [0, MAX_DIMENSIONS],
            "limit": [1, MAX_LIMIT],
            "explicit_range_months": MAX_RANGE_MONTHS,
            "relative_months": [1, MAX_RELATIVE_MONTHS],
        },
        "metrics": {
            name: {
                "label_vi": definition.label_vi,
                "unit": definition.unit,
                "description_vi": definition.description_vi,
                "dimensions": list(definition.dimensions),
                "filters": list(definition.filters),
                "contributions": [_rule_text(rule) for rule in definition.rules],
                "formula": definition.derived.text_vi if definition.derived else None,
            }
            for name, definition in METRICS.items()
        },
        "dimensions": {
            name: {"label_vi": dim.label_vi, "key_format": dim.key_format, "description_vi": dim.description_vi}
            for name, dim in DIMENSIONS.items()
        },
        "filters": {
            "category": list(CATEGORY_CODES),
            "direction": list(DIRECTIONS),
            "transaction_type": list(TRANSACTION_TYPE_CODES),
        },
        "time_range": {
            "explicit": "start_date, end_date (YYYY-MM-DD)",
            "relative": list(RELATIVE_PERIODS),
        },
        "not_supported": {
            "counterparty": "dùng operation=top_counterparties; sổ giao dịch không có cột bên nhận",
        },
    }


def catalog_text() -> str:
    """Compact Vietnamese text of the catalog for the tool description."""
    lines = ["Metric (chiều group được | bộ lọc):"]
    for name, definition in METRICS.items():
        filters = ",".join(definition.filters) or "không"
        lines.append(
            f"- {name}: {definition.label_vi}; chiều {','.join(definition.dimensions)}; lọc {filters}"
        )
    lines.append("Mã danh mục: " + ", ".join(CATEGORY_CODES) + ".")
    lines.append("direction: " + ", ".join(DIRECTIONS) + ". transaction_type: " + ", ".join(TRANSACTION_TYPE_CODES) + ".")
    return "\n".join(lines)
