"""``handoff``: the agent core's decision to give a turn to a typed, confirm-first flow.

The model names a flow and the slots it understood. Nothing here writes: the server validates the
slots (every amount must be in the user's own words or in a fact of this turn, dates must be
ISO), then dispatches straight to the typed flow, which still creates only a draft and waits for
the UI confirmation. Arguments never carry a session, user, snapshot or plan identifier.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ..amount_support import mentioned_amounts
from ..facts import Fact
from .base import ToolContext, ToolOutcome, ToolSpec

MAX_VND = 100_000_000_000
Money = Annotated[int, Field(ge=0, le=MAX_VND, strict=True)]
IsoDate = Annotated[str, Field(min_length=10, max_length=10)]

Flow = Literal["planning", "purchase_draft", "profile_edit", "bill_split"]
ProfileField = Literal[
    "balance", "reserve", "income", "recurring_item", "goal", "household",
    "debts", "assets", "insurance", "annual_obligations", "life_events",
]

_SLOTS_BY_FLOW: dict[str, frozenset[str]] = {
    "planning": frozenset({"goal_name", "horizon_date"}),
    "purchase_draft": frozenset({
        "amount_vnd", "payment_type", "purchase_date", "horizon_date", "term_months",
        "total_fees_vnd", "first_due_date",
    }),
    "profile_edit": frozenset({"field", "amount_vnd"}),
    "bill_split": frozenset(),
}
_MONEY_SLOTS = ("amount_vnd", "total_fees_vnd")
_DATE_SLOTS = ("purchase_date", "horizon_date", "first_due_date")


class HandoffArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    flow: Flow
    reason: str = Field(min_length=1, max_length=120)
    goal_name: str | None = Field(default=None, min_length=1, max_length=80)
    horizon_date: IsoDate | None = None
    amount_vnd: Money | None = None
    payment_type: Literal["cash", "installment", "defer"] | None = None
    purchase_date: IsoDate | None = None
    term_months: int | None = Field(default=None, ge=1, le=60, strict=True)
    total_fees_vnd: Money | None = None
    first_due_date: IsoDate | None = None
    field: ProfileField | None = None

    @model_validator(mode="after")
    def _slots_belong_to_the_flow(self) -> HandoffArguments:
        allowed = _SLOTS_BY_FLOW[self.flow]
        for name in self.slots():
            if name not in allowed:
                # A slot that does not belong to the chosen flow is ignored, not a reason to refuse the handoff.
                setattr(self, name, None)
        for name in _DATE_SLOTS:
            value = getattr(self, name)
            if value is not None:
                try:
                    if date.fromisoformat(value).isoformat() != value:
                        raise ValueError("invalid_date")
                except ValueError as exc:
                    raise ValueError("invalid_date") from exc
        if self.goal_name is not None and any(ord(c) < 32 or ord(c) == 127 for c in self.goal_name):
            raise ValueError("goal_name must be plain text")
        return self

    def slots(self) -> dict[str, object]:
        """The optional slots the model filled, without ``flow`` and ``reason``."""
        return {
            name: value
            for name in (
                "goal_name", "horizon_date", "amount_vnd", "payment_type", "purchase_date",
                "term_months", "total_fees_vnd", "first_due_date", "field",
            )
            if (value := getattr(self, name)) is not None
        }


def handoff_money_arguments(parsed: BaseModel) -> Iterable[int]:
    """Amounts the registry checks against the user's words and this turn's facts."""
    assert isinstance(parsed, HandoffArguments)
    return [value for name in _MONEY_SLOTS if (value := getattr(parsed, name)) is not None]


@dataclass(frozen=True)
class Handoff:
    """A validated handoff: the flow and the slots, nothing else."""

    flow: Flow
    slots: Mapping[str, object]


def validate_handoff(
    arguments: object, *, user_text: str, prior_facts: Mapping[str, Fact]
) -> Handoff | ToolOutcome:
    """Validate raw model arguments; a ``ToolOutcome`` (never raising) says why they were refused."""
    if not isinstance(arguments, dict):
        return ToolOutcome("invalid_arguments", note="arguments_not_object")
    flow = arguments.get("flow")
    if flow not in _SLOTS_BY_FLOW:
        return ToolOutcome("invalid_arguments", note="unknown_flow")
    try:
        parsed = HandoffArguments.model_validate(arguments)
    except ValidationError as exc:
        kinds = {error["type"] for error in exc.errors()}
        note = "unknown_field" if "extra_forbidden" in kinds else "missing_field" if "missing" in kinds else "invalid_value"
        return ToolOutcome("invalid_arguments", note=note)
    except (ValueError, TypeError):
        return ToolOutcome("invalid_arguments", note="invalid_value")
    allowed = set(mentioned_amounts(user_text))
    allowed.update(fact.value for fact in prior_facts.values() if fact.kind == "money_vnd")
    if not all(amount in allowed for amount in handoff_money_arguments(parsed)):
        return ToolOutcome("invalid_arguments", note="unsupported_amount")
    return Handoff(parsed.flow, parsed.slots())


def handoff_handler(arguments: BaseModel, _context: ToolContext) -> ToolOutcome:
    assert isinstance(arguments, HandoffArguments)
    return ToolOutcome("ok")


HANDOFF_SPEC = ToolSpec(
    name="handoff",
    kind="control",
    description=(
        "Chuyển lượt cho luồng có xác nhận trên màn hình khi người dùng muốn tạo hoặc sửa gì: planning (lập "
        "kế hoạch tài chính: goal_name, horizon_date), purchase_draft (tạo bản nháp khoản mua: amount_vnd, "
        "payment_type cash/installment/defer, purchase_date, horizon_date, term_months, total_fees_vnd, "
        "first_due_date), profile_edit (sửa hồ sơ tài chính: field, amount_vnd), bill_split (chia hóa đơn). "
        "Gọi ngay khi người dùng muốn tạo, lập, lưu hoặc sửa gì, kể cả khi còn thiếu tham số: luồng tự hỏi "
        "tiếp phần còn thiếu, đừng hỏi lại trước. "
        "Chỉ điền tham số người dùng đã nói; số tiền phải đúng như người dùng nói, ngày theo dạng YYYY-MM-DD. "
        "reason là một câu ngắn vì sao. Không tự ghi gì."
    ),
    arguments=HandoffArguments,
    handler=handoff_handler,
)

SPECS = (HANDOFF_SPEC,)
