"""Forecast and what-if tools: cash-flow forecast, purchase simulation, option comparison,
goal funding and scenario simulation.

None of these writes. ``/tools/simulate-purchase`` stores a ``scenarios`` row; here the same pure
``finance.simulate_purchase`` runs in memory so a chat turn never leaves a row behind. Money the
user states (a price, a monthly amount) is listed in ``MONEY_ARGUMENTS`` so the registry can check
it against the user's own words before the handler runs.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ...advice import GoalAdviceInput, goal_funding_brief, valid_target_months
from ...finance import simulate_purchase
from ...forecasting import forecast_cashflow
from ...ledger_forecast import LedgerForecastError
from ...profile_context import build_profile_context
from ...scenario import (
    CategoryChange,
    IncomeChange,
    MonthlyAmount,
    round_half_up_div,
    simulate_scenario,
)
from ...semantic.registry import _LEDGER_CATEGORIES
from ..read_tools import (
    MonthlyForecastReadResult,
    ReadToolError,
    ReadToolRegistry,
    bind_authenticated_read_context,
)
from ._support import (
    INCOME_CATEGORIES,
    PAYMENT_LABELS,
    canonical_date,
    complete_month_window,
    finance_snapshot,
    ledger_groups,
    load_profile,
    monthly_series,
    parse_iso_date,
    vn_date,
    window_text,
    within_horizon,
)
from .base import ToolContext, ToolFact, ToolOutcome, ToolSpec

MAX_VND = 100_000_000_000
MAX_OPTIONS = 5
Money = Annotated[int, Field(gt=0, le=MAX_VND, strict=True)]
IsoDate = Annotated[str, Field(min_length=10, max_length=10)]


# --- forecast_cashflow ----------------------------------------------------------------------


class ForecastCashflowArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    horizon_date: IsoDate

    @field_validator("horizon_date")
    @classmethod
    def _canonical(cls, value: str) -> str:
        return canonical_date(value)  # type: ignore[return-value]


def forecast_cashflow_handler(arguments: BaseModel, context: ToolContext) -> ToolOutcome:
    assert isinstance(arguments, ForecastCashflowArguments)
    with context.connection_factory() as connection:
        profile = load_profile(connection, context.session_id)
    snapshot = finance_snapshot(profile)
    horizon = parse_iso_date(arguments.horizon_date)
    if not within_horizon(snapshot, horizon):
        return ToolOutcome("invalid_arguments", note="horizon_out_of_range")
    result = forecast_cashflow(snapshot, horizon)
    series = result.series
    end = series[-1]
    lowest = min(series, key=lambda point: (point.median_vnd, point.date))
    h_iso = horizon.isoformat()
    sim = {"source": "forecast", "scope": "all"}
    facts = [
        ToolFact(
            f"số dư dự kiến ngày {vn_date(horizon)}", "money_vnd", end.median_vnd,
            role="balance", metric="forecast_balance", period=h_iso, **sim,  # type: ignore[arg-type]
        ),
        ToolFact(
            f"số dư dự kiến thấp nhất đến ngày {vn_date(horizon)}", "money_vnd", lowest.median_vnd,
            role="balance", metric="forecast_min_balance", period=h_iso, **sim,  # type: ignore[arg-type]
        ),
        ToolFact("ngày số dư dự kiến thấp nhất", "date", lowest.date),
        ToolFact(
            f"số dư ở kịch bản xấu (ước lượng thấp) ngày {vn_date(horizon)}",
            "money_vnd",
            end.p10_vnd,
            role="balance", metric="forecast_p10_balance", period=h_iso, **sim,  # type: ignore[arg-type]
        ),
    ]
    below = next((point for point in series if point.median_vnd < snapshot.reserve_vnd), None)
    if below is not None:
        facts.append(ToolFact("ngày đầu tiên số dư dự kiến xuống dưới quỹ dự phòng", "date", below.date))
        deepest = snapshot.reserve_vnd - lowest.median_vnd
        facts.append(
            ToolFact(
                "mức thiếu so với quỹ dự phòng ở thời điểm thấp nhất", "money_vnd", deepest,
                role="reserve", metric="reserve_shortfall", period=h_iso, **sim,  # type: ignore[arg-type]
            )
        )
    return ToolOutcome("ok", tuple(facts))


# --- simulate_purchase / compare_payment_options --------------------------------------------


class _PurchaseFields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    amount_vnd: Money
    payment_type: Literal["cash", "installment", "defer"]
    purchase_date: IsoDate
    term_months: int | None = Field(default=None, ge=1, le=60, strict=True)
    total_fees_vnd: int | None = Field(default=None, ge=0, le=MAX_VND, strict=True)
    first_due_date: IsoDate | None = None

    @field_validator("purchase_date", "first_due_date")
    @classmethod
    def _canonical(cls, value: str | None) -> str | None:
        return canonical_date(value)


class SimulatePurchaseArguments(_PurchaseFields):
    horizon_date: IsoDate

    @field_validator("horizon_date")
    @classmethod
    def _canonical_horizon(cls, value: str) -> str:
        return canonical_date(value)  # type: ignore[return-value]


class PurchaseOption(_PurchaseFields):
    pass


class ComparePaymentOptionsArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    horizon_date: IsoDate
    options: list[PurchaseOption] = Field(min_length=2, max_length=MAX_OPTIONS)

    @field_validator("horizon_date")
    @classmethod
    def _canonical_horizon(cls, value: str) -> str:
        return canonical_date(value)  # type: ignore[return-value]


def _run_purchase(snapshot: Any, fields: _PurchaseFields, horizon: date) -> dict[str, Any]:
    return simulate_purchase(
        snapshot,
        amount_vnd=fields.amount_vnd,
        payment_type=fields.payment_type,
        purchase_date=parse_iso_date(fields.purchase_date),
        horizon_date=horizon,
        term_months=fields.term_months,
        total_fees_vnd=fields.total_fees_vnd,
        first_due_date=None if fields.first_due_date is None else parse_iso_date(fields.first_due_date),
    )


def _purchase_facts(result: dict[str, Any], horizon: date, prefix: str) -> list[ToolFact]:
    payment = PAYMENT_LABELS[result["payment_type"]]
    scope = f"{prefix}{payment}"
    until = vn_date(horizon)
    lowest_point = min(result["series"], key=lambda point: (point["balance_vnd"], point["date"]))
    shortfall = result["reserve_shortfall_vnd"]
    h_iso = horizon.isoformat()
    sim = {"source": "simulation", "scope": "all"}
    facts = [
        ToolFact(
            f"số dư thấp nhất đến ngày {until} nếu {scope}", "money_vnd", result["minimum_balance_vnd"],
            role="balance", metric="simulated_min_balance", period=h_iso, **sim,  # type: ignore[arg-type]
        ),
        ToolFact(
            f"ngày số dư thấp nhất nếu {scope}", "date", date.fromisoformat(lowest_point["date"])
        ),
        ToolFact(
            f"có xuống dưới quỹ dự phòng đến ngày {until} nếu {scope} không",
            "text",
            "có" if shortfall > 0 else "không",
        ),
    ]
    if shortfall > 0:
        facts.append(
            ToolFact(
                f"mức thiếu so với quỹ dự phòng nếu {scope}", "money_vnd", shortfall,
                role="reserve", metric="reserve_shortfall", period=h_iso, **sim,  # type: ignore[arg-type]
            )
        )
    facts.append(
        ToolFact(
            f"tổng số tiền phải trả nếu {scope}", "money_vnd", result["total_cost_vnd"],
            role="payment", metric="total_cost", period=h_iso, **sim,  # type: ignore[arg-type]
        )
    )
    facts.append(
        ToolFact(
            f"tổng phí nếu {scope}", "money_vnd", result["fees_vnd"],
            role="fee", metric="total_fees", period=h_iso, **sim,  # type: ignore[arg-type]
        )
    )
    if result["payment_type"] == "installment":
        facts.append(
            ToolFact(
                f"tiền trả mỗi kỳ đầu nếu {scope}", "money_vnd", result["schedule"][0]["amount_vnd"],
                role="payment", metric="installment_amount", period=h_iso, **sim,  # type: ignore[arg-type]
            )
        )
        facts.append(ToolFact(f"số kỳ trả nếu {scope}", "count", len(result["schedule"])))
    return facts


def simulate_purchase_handler(arguments: BaseModel, context: ToolContext) -> ToolOutcome:
    assert isinstance(arguments, SimulatePurchaseArguments)
    with context.connection_factory() as connection:
        profile = load_profile(connection, context.session_id)
    snapshot = finance_snapshot(profile)
    horizon = parse_iso_date(arguments.horizon_date)
    if not within_horizon(snapshot, horizon):
        return ToolOutcome("invalid_arguments", note="horizon_out_of_range")
    result = _run_purchase(snapshot, arguments, horizon)
    return ToolOutcome("ok", tuple(_purchase_facts(result, horizon, "")))


def compare_payment_options_handler(arguments: BaseModel, context: ToolContext) -> ToolOutcome:
    assert isinstance(arguments, ComparePaymentOptionsArguments)
    with context.connection_factory() as connection:
        profile = load_profile(connection, context.session_id)
    snapshot = finance_snapshot(profile)
    horizon = parse_iso_date(arguments.horizon_date)
    if not within_horizon(snapshot, horizon):
        return ToolOutcome("invalid_arguments", note="horizon_out_of_range")
    facts: list[ToolFact] = []
    for index, option in enumerate(arguments.options, start=1):
        result = _run_purchase(snapshot, option, horizon)
        facts.extend(_purchase_facts(result, horizon, f"chọn phương án {index} là "))
    return ToolOutcome("ok", tuple(facts))


# --- goal_funding ---------------------------------------------------------------------------


class GoalFundingArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    target_amount_vnd: Money
    target_months: int | None = Field(default=None, ge=1, le=120, strict=True)
    goal_name: str | None = Field(default=None, min_length=1, max_length=60)

    @field_validator("target_months")
    @classmethod
    def _valid_months(cls, value: int | None) -> int | None:
        if value is not None and not valid_target_months(value):
            raise ValueError("target_months out of range")
        return value


def _monthly_forecast_net(context: ToolContext, connection: Any) -> int | None:
    try:
        read_context = bind_authenticated_read_context(
            connection,
            authenticated_session_id=context.session_id,
            expected_snapshot_id=context.snapshot_id,
        )
        forecast = ReadToolRegistry(read_context).execute(ReadToolRegistry.MONTHLY_FORECAST, {})
    except (ReadToolError, LedgerForecastError):
        return None
    return forecast.predicted_net_vnd if isinstance(forecast, MonthlyForecastReadResult) else None


def goal_funding_handler(arguments: BaseModel, context: ToolContext) -> ToolOutcome:
    assert isinstance(arguments, GoalFundingArguments)
    with context.connection_factory() as connection:
        profile = load_profile(connection, context.session_id)
        profile_context = build_profile_context(connection, context.session_id, profile)
        if profile_context is None:
            return ToolOutcome("no_data", note="no_profile_context")
        window = complete_month_window(connection, context.session_id, 1)
        category_spend = None
        if window is not None:
            category_spend = ledger_groups(connection, context.session_id, "actual_expense", window, "category") or None
        forecast_net = _monthly_forecast_net(context, connection)
    assessment = profile_context["assessment"]
    brief = goal_funding_brief(
        GoalAdviceInput(
            goal_vnd=arguments.target_amount_vnd,
            target_months=arguments.target_months,
            balance_vnd=profile["balance_vnd"],
            reserve_vnd=profile["reserve_vnd"],
            income_basis_vnd=assessment["monthly_income_basis_vnd"],
            expense_basis_vnd=assessment["monthly_expense_basis_vnd"],
            unrecorded_debt_payment_vnd=sum(
                item["monthly_payment_vnd"]
                for item in profile_context["debts"]
                if item["recorded_in_ledger_category"] is None
            ),
            reserve_gap_vnd=assessment["reserve_gap_vnd"],
            forecast_net_vnd=forecast_net,
            category_spend_vnd=category_spend,
        )
    )
    return ToolOutcome("ok", tuple(_goal_facts(brief, arguments)), _goal_note(brief))


def _goal_note(brief: dict[str, Any]) -> str | None:
    if brief["monthly_capacity_vnd"] <= 0:
        return "surplus_not_positive"
    return None


def _goal_facts(brief: dict[str, Any], arguments: GoalFundingArguments) -> list[ToolFact]:
    facts: list[ToolFact] = []
    if arguments.goal_name is not None:
        facts.append(ToolFact("tên mục tiêu đang xét", "text", arguments.goal_name))
    capacity = brief["monthly_capacity_vnd"]
    facts.append(
        ToolFact(
            "khả năng để dành mỗi tháng (thu trừ chi, trừ khoản nợ chưa ghi sổ, lấy mức thấp hơn của dự báo; âm là thiếu hụt)",
            "money_vnd",
            capacity,
            role="net_cashflow", metric="monthly_capacity", scope="all", source="simulation",
        )
    )
    facts.append(
        ToolFact(
            "tiền nhàn rỗi hiện có ngoài quỹ dự phòng", "money_vnd", brief["free_cash_vnd"],
            role="balance", metric="free_cash", scope="all", source="profile_declared",
        )
    )
    facts.append(
        ToolFact(
            "số tiền còn phải gom thêm cho mục tiêu", "money_vnd", brief["need_more_vnd"],
            role="goal_amount", metric="goal_need_more", scope="goal", source="simulation",
        )
    )
    if brief["months_at_capacity"] is not None:
        facts.append(ToolFact("số tháng gom đủ nếu để dành đều theo khả năng hiện tại", "count", brief["months_at_capacity"]))
    if brief["reserve_gap_vnd"] > 0:
        facts.append(
            ToolFact(
                "số tiền quỹ dự phòng còn thiếu", "money_vnd", brief["reserve_gap_vnd"],
                role="reserve", metric="reserve_gap", scope="all", source="profile_declared",
            )
        )
        if brief["months_reserve_and_goal"] is not None:
            facts.append(
                ToolFact(
                    "số tháng gom đủ cả quỹ dự phòng còn thiếu và mục tiêu",
                    "count",
                    brief["months_reserve_and_goal"],
                )
            )
    if brief["target_months"] is not None:
        facts.append(ToolFact("số tháng mong muốn để đạt mục tiêu", "count", brief["target_months"]))
        facts.append(
            ToolFact(
                "số tiền cần để dành mỗi tháng để kịp hạn", "money_vnd", brief["required_per_month_vnd"],
                role="goal_amount", metric="required_per_month", scope="goal", source="simulation",
            )
        )
        facts.append(
            ToolFact(
                "số tiền còn thiếu mỗi tháng so với khả năng hiện tại", "money_vnd", brief["gap_per_month_vnd"],
                role="goal_amount", metric="gap_per_month", scope="goal", source="simulation",
            )
        )
        facts.append(
            ToolFact(
                "kịp hạn mong muốn với khả năng hiện tại không",
                "text",
                "kịp" if brief["target_feasible"] else "chưa kịp",
            )
        )
    if brief["trim_per_month_vnd"] > 0:
        facts.append(
            ToolFact(
                "số tiền cắt giảm mỗi tháng nếu bớt một nửa giải trí và mua sắm",
                "money_vnd",
                brief["trim_per_month_vnd"],
                role="other", metric="trim_per_month", scope="all", source="simulation",
            )
        )
        if brief["months_with_trim"] is not None:
            facts.append(
                ToolFact("số tháng gom đủ nếu cắt giảm như trên", "count", brief["months_with_trim"])
            )
    return facts


# --- simulate_scenario ----------------------------------------------------------------------


class ScenarioAdjustment(BaseModel):
    """One change. Fill exactly one of three shapes: (category, change_bp), (label,
    monthly_amount_vnd, direction) or (income_change_bp)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    category: str | None = Field(default=None, min_length=1, max_length=32)
    change_bp: int | None = Field(default=None, ge=-10_000, le=10_000, strict=True)
    label: str | None = Field(default=None, min_length=1, max_length=40)
    monthly_amount_vnd: Money | None = None
    direction: Literal["income", "expense"] | None = None
    income_change_bp: int | None = Field(default=None, ge=-10_000, le=10_000, strict=True)

    @model_validator(mode="after")
    def _one_shape(self) -> ScenarioAdjustment:
        by_category = self.category is not None or self.change_bp is not None
        by_amount = any(v is not None for v in (self.label, self.monthly_amount_vnd, self.direction))
        by_income = self.income_change_bp is not None
        if by_category + by_amount + by_income != 1:
            raise ValueError("fill exactly one adjustment shape")
        if by_category and (self.category is None or self.change_bp is None):
            raise ValueError("category and change_bp go together")
        if by_amount and (self.label is None or self.monthly_amount_vnd is None or self.direction is None):
            raise ValueError("label, monthly_amount_vnd and direction go together")
        return self


class SimulateScenarioArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    months_basis: int = Field(default=3, ge=3, le=12, strict=True)
    adjustments: list[ScenarioAdjustment] = Field(min_length=1, max_length=5)
    target_amount_vnd: Money | None = None
    starting_amount_vnd: int | None = Field(default=None, ge=0, le=MAX_VND, strict=True)


def simulate_scenario_handler(arguments: BaseModel, context: ToolContext) -> ToolOutcome:
    assert isinstance(arguments, SimulateScenarioArguments)
    with context.connection_factory() as connection:
        series, window = monthly_series(connection, context.session_id, arguments.months_basis)
        category_totals = (
            ledger_groups(connection, context.session_id, "actual_expense", window, "category") if window else {}
        )
    if not series or window is None:
        return ToolOutcome("no_data", note="no_ledger_rows")
    months = len(series)
    income_avg = round_half_up_div(sum(row[1] for row in series), months)
    expense_avg = round_half_up_div(sum(row[2] for row in series), months)
    category_avg = {code: round_half_up_div(total, months) for code, total in category_totals.items()}
    adjustments: list[CategoryChange | MonthlyAmount | IncomeChange] = []
    for item in arguments.adjustments:
        if item.category is not None and item.change_bp is not None:
            if item.category not in _LEDGER_CATEGORIES or item.category in INCOME_CATEGORIES:
                return ToolOutcome("invalid_arguments", note="unknown_category")
            category_avg.setdefault(item.category, 0)
            adjustments.append(CategoryChange(item.category, item.change_bp))
        elif item.income_change_bp is not None:
            adjustments.append(IncomeChange(item.income_change_bp))
        else:
            assert item.monthly_amount_vnd is not None and item.direction is not None
            adjustments.append(MonthlyAmount(item.direction, item.monthly_amount_vnd))
    result = simulate_scenario(
        monthly_income_vnd=income_avg,
        monthly_expense_vnd=expense_avg,
        category_expense_vnd=category_avg,
        adjustments=adjustments,
        target_amount_vnd=arguments.target_amount_vnd,
        starting_amount_vnd=arguments.starting_amount_vnd or 0,
    )
    keys = [row[0] for row in series]
    span = window_text(keys)
    code = keys[0] if len(keys) == 1 else f"{keys[0]}..{keys[-1]}"
    facts = [
        ToolFact(
            f"thu nhập trung bình mỗi tháng trước điều chỉnh ({span})", "money_vnd", result.income_before_vnd,
            role="income", metric="total_income", period=code, scope="all", source="ledger",
        ),
        ToolFact(
            f"chi tiêu trung bình mỗi tháng trước điều chỉnh ({span})", "money_vnd", result.expense_before_vnd,
            role="expense", metric="actual_expense", period=code, scope="all", source="ledger",
        ),
        _surplus_fact("trước", span, result.surplus_before_vnd, code),
        ToolFact(
            "thu nhập mỗi tháng sau điều chỉnh", "money_vnd", result.income_after_vnd,
            role="income", metric="scenario_income", scope="all", source="simulation",
        ),
        ToolFact(
            "chi tiêu mỗi tháng sau điều chỉnh", "money_vnd", result.expense_after_vnd,
            role="expense", metric="scenario_expense", scope="all", source="simulation",
        ),
        _surplus_fact("sau", span, result.surplus_after_vnd, None),
    ]
    # Signed server-computed changes (after minus before), so "giảm/tăng" has a fact to rest on.
    facts.extend(
        [
            ToolFact(
                "thay đổi chi tiêu mỗi tháng do điều chỉnh (sau trừ trước, âm là giảm)", "money_vnd",
                result.expense_after_vnd - result.expense_before_vnd,
                role="change", metric="scenario_expense", period=code, scope="all", source="simulation",
            ),
            ToolFact(
                "thay đổi dòng tiền ròng mỗi tháng do điều chỉnh (sau trừ trước, âm là giảm)", "money_vnd",
                result.surplus_after_vnd - result.surplus_before_vnd,
                role="change", metric="scenario_net_cashflow", period=code, scope="all", source="simulation",
            ),
        ]
    )
    note = None if months == arguments.months_basis else "fewer_months_than_requested"
    if result.target_vnd is not None:
        if result.months_to_target_before is not None:
            facts.append(ToolFact("số tháng đạt mục tiêu trước điều chỉnh", "count", result.months_to_target_before))
        if result.months_to_target_after is not None:
            facts.append(ToolFact("số tháng đạt mục tiêu sau điều chỉnh", "count", result.months_to_target_after))
        else:
            note = note or "surplus_not_positive"
    return ToolOutcome("ok", tuple(facts), note)


def _surplus_fact(when: str, span: str, surplus: int, code: str | None) -> ToolFact:
    """Signed monthly surplus; a negative value means a monthly shortfall and stays negative."""
    return ToolFact(
        f"thặng dư/thiếu hụt mỗi tháng {when} điều chỉnh" + (f" ({span})" if when == "trước" else "") + " (âm là thiếu)",
        "money_vnd",
        surplus,
        role="net_cashflow",
        metric="net_cashflow" if code else "scenario_net_cashflow",
        period=code,
        scope="all",
        source="ledger" if code else "simulation",
    )


# --- money arguments the registry must find in the user's words -----------------------------

MoneyExtractor = Callable[[BaseModel], Iterable[int]]


def _purchase_money(fields: _PurchaseFields) -> list[int]:
    values = [fields.amount_vnd]
    if fields.total_fees_vnd is not None:
        values.append(fields.total_fees_vnd)
    return values


def _purchase_money_args(arguments: BaseModel) -> Iterable[int]:
    assert isinstance(arguments, SimulatePurchaseArguments)
    return _purchase_money(arguments)


def _compare_money_args(arguments: BaseModel) -> Iterable[int]:
    assert isinstance(arguments, ComparePaymentOptionsArguments)
    return [value for option in arguments.options for value in _purchase_money(option)]


def _goal_money_args(arguments: BaseModel) -> Iterable[int]:
    assert isinstance(arguments, GoalFundingArguments)
    return [arguments.target_amount_vnd]


def _scenario_money_args(arguments: BaseModel) -> Iterable[int]:
    assert isinstance(arguments, SimulateScenarioArguments)
    values = [item.monthly_amount_vnd for item in arguments.adjustments if item.monthly_amount_vnd is not None]
    if arguments.target_amount_vnd is not None:
        values.append(arguments.target_amount_vnd)
    if arguments.starting_amount_vnd is not None and arguments.starting_amount_vnd > 0:
        values.append(arguments.starting_amount_vnd)
    return values


FORECAST_CASHFLOW_SPEC = ToolSpec(
    name="forecast_cashflow",
    kind="read",
    description=(
        "Dự báo số dư tiền mặt theo từng ngày từ hôm nay đến một ngày cho trước, dựa trên các khoản thu chi "
        "định kỳ và sắp tới đã khai báo: số dư cuối kỳ, số dư thấp nhất và ngày đó, ngày đầu tiên xuống dưới "
        "quỹ dự phòng nếu có. horizon_date dạng YYYY-MM-DD, không trước ngày hồ sơ và không quá ba năm sau."
    ),
    arguments=ForecastCashflowArguments,
    handler=forecast_cashflow_handler,
)
SIMULATE_PURCHASE_SPEC = ToolSpec(
    name="simulate_purchase",
    kind="simulate",
    description=(
        "Mô phỏng ảnh hưởng của một khoản mua lên số dư đến một ngày: số dư thấp nhất, có thủng quỹ dự phòng "
        "không, tiền trả mỗi kỳ, tổng phí. Không lưu gì. amount_vnd phải là số tiền người dùng đã nói. "
        "payment_type: cash (trả thẳng), installment (trả góp, bắt buộc term_months 1-60, total_fees_vnd và "
        "first_due_date) hoặc defer (hoãn). purchase_date, horizon_date, first_due_date dạng YYYY-MM-DD; "
        "purchase_date không trước ngày hồ sơ. Không bịa phí: hãy hỏi lại người dùng nếu chưa biết."
    ),
    arguments=SimulatePurchaseArguments,
    handler=simulate_purchase_handler,
)
COMPARE_OPTIONS_SPEC = ToolSpec(
    name="compare_payment_options",
    kind="simulate",
    description=(
        "So sánh 2 đến 5 cách thanh toán cho cùng một khoản mua (ví dụ trả thẳng với trả góp) đến cùng một "
        "ngày: mỗi phương án cho số dư thấp nhất, tổng phải trả và có thủng quỹ dự phòng không. Không lưu "
        "gì. Mỗi phần tử trong options có các trường như tool simulate_purchase (không có horizon_date); "
        "horizon_date dạng YYYY-MM-DD dùng chung. Số tiền và phí phải do người dùng đã nói."
    ),
    arguments=ComparePaymentOptionsArguments,
    handler=compare_payment_options_handler,
)
GOAL_FUNDING_SPEC = ToolSpec(
    name="goal_funding",
    kind="simulate",
    description=(
        "Xem một khoản tiền mục tiêu (giá món định mua hoặc số muốn gom) gom được trong bao lâu từ dòng tiền "
        "hiện có: khả năng để dành mỗi tháng, số tiền còn thiếu, số tháng cần, mức cần để dành mỗi tháng nếu "
        "có hạn, và kịch bản bớt giải trí, mua sắm. target_amount_vnd phải là số người dùng đã nói; "
        "target_months (1-120) chỉ điền khi người dùng nêu hạn; goal_name là tên gọi ngắn, tuỳ chọn."
    ),
    arguments=GoalFundingArguments,
    handler=goal_funding_handler,
)
SIMULATE_SCENARIO_SPEC = ToolSpec(
    name="simulate_scenario",
    kind="simulate",
    description=(
        "Thử giả định 'nếu mình đổi thế này thì sao' trên thu chi trung bình các tháng trọn vẹn gần nhất: "
        "thu, chi, thặng dư trung bình trước và sau, và số tháng đạt mục tiêu nếu có. months_basis 3-12. "
        "adjustments tối đa 5 mục, mỗi mục điền đúng một dạng: {category, change_bp} đổi chi tiêu một danh "
        "mục (food, housing, utilities, transport, family_support, education, lifestyle, medical, shopping) "
        "theo điểm cơ bản từ -10000 đến 10000 (-2000 là giảm 20%); {label, monthly_amount_vnd, direction} "
        "thêm khoản thu hoặc chi cố định mỗi tháng (direction income hoặc expense); {income_change_bp} đổi "
        "thu nhập theo điểm cơ bản. target_amount_vnd và starting_amount_vnd (số tiền đã có) tuỳ chọn. Số "
        "tiền phải do người dùng đã nói. Không lưu gì."
    ),
    arguments=SimulateScenarioArguments,
    handler=simulate_scenario_handler,
)

SPECS = (
    FORECAST_CASHFLOW_SPEC,
    SIMULATE_PURCHASE_SPEC,
    COMPARE_OPTIONS_SPEC,
    GOAL_FUNDING_SPEC,
    SIMULATE_SCENARIO_SPEC,
)

MONEY_ARGUMENTS: dict[str, MoneyExtractor] = {
    "simulate_purchase": _purchase_money_args,
    "compare_payment_options": _compare_money_args,
    "goal_funding": _goal_money_args,
    "simulate_scenario": _scenario_money_args,
}
