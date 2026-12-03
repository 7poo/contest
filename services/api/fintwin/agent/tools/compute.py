"""``compute``: arithmetic over facts already gathered (the handoff spec lives in ``control.py``).

``compute`` is how the model asks for a difference or a share without doing arithmetic itself:
it names fact ids from the same turn and the server calculates in integers (or exact decimals
for ratios)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..facts import Fact
from .base import ToolContext, ToolFact, ToolOutcome, ToolSpec

_RATIO_PLACES = Decimal("0.000001")
_NUMERIC_KINDS = ("money_vnd", "count", "ratio")
_SHORT = 80

FactId = Annotated[str, Field(pattern=r"^f[0-9]{1,4}$", max_length=5)]


class ComputeArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    op: Literal["difference", "sum", "ratio", "percent_change"]
    fact_ids: list[FactId] = Field(min_length=2, max_length=5)


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(_RATIO_PLACES, rounding=ROUND_HALF_UP)


def _short(label: str) -> str:
    return label if len(label) <= _SHORT else label[: _SHORT - 1].rstrip() + "…"


def _as_number(fact: Fact) -> int | Decimal:
    value = fact.value
    return value if isinstance(value, int) else Decimal(str(value))


_RATIO_ROLES = {
    ("expense", "income"): "expense_share",
    ("net_cashflow", "income"): "saving_share",
}


def _joined(values: list[str | None]) -> str | None:
    """The shared value, or ``a..b`` (first to last) when sources differ; None if any is unknown."""
    if any(value is None for value in values):
        return None
    unique = list(dict.fromkeys(values))  # type: ignore[arg-type]
    return unique[0] if len(unique) == 1 else f"{unique[0]}..{unique[-1]}"


def _combine(op: str, facts: list[Fact], roles: set[str]) -> dict[str, str | None]:
    """Meaning metadata of a result: ``change`` for deltas, the shared role for a sum."""
    if op == "difference" and (facts[0].role, facts[-1].role) == ("income", "expense"):
        role: str | None = "net_cashflow"  # income minus expense is a net flow, sign kept
    elif op in ("difference", "percent_change"):
        role = "change"
    elif op == "sum":
        role = next(iter(roles)) if len(roles) == 1 else None
    else:
        role = _RATIO_ROLES.get((facts[0].role, facts[-1].role), "other")  # type: ignore[arg-type]
    metrics = list(dict.fromkeys(fact.metric for fact in facts))
    scopes = list(dict.fromkeys(fact.scope for fact in facts))
    return {
        "role": role,
        "metric": metrics[0] if len(metrics) == 1 else None,
        "period": _joined([fact.period for fact in facts]),
        "scope": scopes[0] if len(scopes) == 1 else _joined(scopes),  # type: ignore[arg-type]
        "source": "compute",
    }


def compute_handler(arguments: BaseModel, context: ToolContext) -> ToolOutcome:
    assert isinstance(arguments, ComputeArguments)
    facts: list[Fact] = []
    for fact_id in arguments.fact_ids:
        fact = context.prior_facts.get(fact_id)
        if fact is None:
            return ToolOutcome("invalid_arguments", note="unknown_fact_id")
        facts.append(fact)
    kind = facts[0].kind
    if kind not in _NUMERIC_KINDS or any(fact.kind != kind for fact in facts):
        return ToolOutcome("invalid_arguments", note="fact_kinds_differ")
    op = arguments.op
    if op != "sum" and len(facts) != 2:
        return ToolOutcome("invalid_arguments", note="needs_two_facts")

    roles = {fact.role for fact in facts if fact.role is not None}
    income_minus_expense = op == "difference" and (facts[0].role, facts[-1].role) == ("income", "expense")
    if op in ("sum", "difference") and len(roles) > 1 and not income_minus_expense:
        # income + expense, balance - debt ...: the answer would have no meaning.
        return ToolOutcome("invalid_arguments", note="incompatible_roles")
    first, second = facts[0], facts[-1]
    a, b = _as_number(first), _as_number(second)
    labels = [_short(fact.label) for fact in facts]
    result: int | Decimal
    result_kind = kind
    if op == "sum":
        result = sum((_as_number(fact) for fact in facts), start=0)
        label = "tổng của " + "; ".join(labels)
    elif op == "difference":
        result = a - b
        label = f"chênh lệch: {labels[0]} trừ {labels[1]}"
    elif op == "ratio":
        if b == 0:
            return ToolOutcome("no_data", note="division_by_zero")
        result = _quantize(Decimal(a) / Decimal(b))
        result_kind = "ratio"
        label = f"tỷ lệ: {labels[0]} so với {labels[1]}"
    else:
        if a == 0:
            return ToolOutcome("no_data", note="division_by_zero")
        # Signed: the denominator is |a| so the sign of the result is the direction of the change.
        result = _quantize((Decimal(b) - Decimal(a)) / abs(Decimal(a)))
        result_kind = "ratio"
        label = f"mức thay đổi từ {labels[0]} sang {labels[1]}"
    if result_kind == "count" and isinstance(result, int) and result < 0:
        return ToolOutcome("invalid_arguments", note="negative_count_result")
    if result_kind == "ratio" and not isinstance(result, Decimal):
        result = Decimal(result)
    meaning = _combine(op, facts, roles)
    return ToolOutcome("ok", (ToolFact(label, result_kind, result, **meaning),))  # type: ignore[arg-type]


COMPUTE_SPEC = ToolSpec(
    name="compute",
    kind="compute",
    description=(
        "Tính chênh lệch, tổng, tỷ lệ hoặc phần trăm thay đổi giữa các con số đã tra trong lượt này, bằng "
        "cách nêu mã fact (f1, f2...). Không tự tính nhẩm. op: difference (fact đầu trừ fact sau), sum "
        "(2-5 fact), ratio (fact đầu chia fact sau), percent_change (từ fact đầu sang fact sau). difference, "
        "ratio, percent_change cần đúng 2 fact. Các fact phải cùng loại (cùng là tiền, cùng là số đếm hoặc "
        "cùng là tỷ lệ). Số có dấu: dòng tiền âm là thiếu hụt. sum và difference chỉ dùng cho các fact cùng ý nghĩa "
        "(không cộng thu với chi; thu trừ chi thì được)."
    ),
    arguments=ComputeArguments,
    handler=compute_handler,
)

SPECS = (COMPUTE_SPEC,)
