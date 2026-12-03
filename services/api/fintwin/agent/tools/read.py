"""Read tools: ledger queries, the financial profile and cash-flow steadiness.

Every handler opens its own read-only connection, computes each figure on the server and returns
facts with self-explanatory Vietnamese labels. Labels carry the period and category; the only
user-entered text (a goal name, a counterparty alias) travels as a ``text`` fact.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ...cashflow import cashflow_stability
from ...profile_context import build_profile_context
from ...semantic import definitions as semantic_defs
from ...semantic.compiler import (
    CompilerResult,
    DimensionName,
    ExplicitRange,
    MetricName,
    OrderBy,
    QueryFilters,
    RelativeRange,
    StructuredQuery,
    UnsupportedCombination,
    execute_structured_query,
)
from ...semantic.query import SemanticQuery, execute_semantic_query
from ..insights import period_label
from ._support import (
    category_text,
    group_period,
    load_profile,
    metric_role,
    metric_text,
    month_text,
    monthly_series,
    period_code,
    vn_date,
    window_text,
)
from .base import ToolContext, ToolFact, ToolOutcome, ToolSpec

MAX_GROUP_FACTS = 31
MAX_LIST_FACTS = 20
MAX_STRUCTURED_FACTS = 60
MAX_GOAL_FACTS = 6

_DIRECTION_TEXT = {"income": "thu", "expense": "chi"}
_VERDICT_TEXT = {
    "steady": "thu và chi giữa các tháng gần như bằng nhau, tháng nào cũng còn dư",
    "fairly_steady": "tháng nào cũng còn dư nhưng thu hoặc chi dao động nhẹ giữa các tháng",
    "uneven": "tháng nào cũng còn dư nhưng thu hoặc chi dao động khá lớn giữa các tháng",
    "shortfall": "có tháng chi nhiều hơn thu",
}
_SPENDING_TEXT = {
    "comfortable": "chi tiêu chiếm phần nhỏ trong thu nhập, còn dư nhiều",
    "tight": "chi tiêu chiếm phần lớn thu nhập, còn dư ít",
    "overspending": "chi tiêu bằng hoặc vượt thu nhập",
}


def _fraction(bp: int) -> Decimal:
    return Decimal(bp) / Decimal(10_000)


def _months_text(value: float | None) -> str | None:
    return None if value is None else f"{value:g} tháng chi tiêu".replace(".", ",")


class NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


# --- semantic_query -------------------------------------------------------------------------


def _group_name(group_by: str, key: str) -> str:
    if group_by == "category":
        return category_text(key)
    if group_by == "month":
        return month_text(key)
    if group_by == "date":
        return f"ngày {vn_date(date.fromisoformat(key))}"
    return key


def _ranking_fact(metric: str, direction: str) -> ToolFact:
    """Marker that the server ranked the rows above, so one top row (limit 1) still backs "nhiều nhất"."""
    order = "từ cao xuống thấp" if direction == "desc" else "từ thấp lên cao"
    definition = semantic_defs.METRICS.get(metric)
    return ToolFact(
        "các dòng trên đã được máy chủ xếp hạng theo",
        "text",
        f"{definition.label_vi if definition else metric_text(metric)} {order}",
        role="label",
        metric="ranking",
        source="ledger",
    )


def _metric_facts(result: dict[str, Any], query: SemanticQuery) -> ToolOutcome:
    metric = str(result["metric"])
    start, end = date.fromisoformat(result["period_start"]), date.fromisoformat(result["period_end"])
    period = period_label(start, end)
    code = period_code(start, end)
    role = metric_role(metric)
    scope_code = query.category or "all"
    subject = metric_text(metric)
    groups = result.get("groups")
    ratio = result["unit"] == "ratio"
    if query.group_by is not None:
        if not groups:
            return ToolOutcome("no_data", note="no_ledger_rows")
        facts: list[ToolFact] = []
        for group in groups[:MAX_GROUP_FACTS]:
            name = _group_name(query.group_by, group["key"])
            label = f"{subject} {name}" if query.group_by in ("month", "date") else f"{subject} {name} {period}"
            facts.append(
                ToolFact(
                    label,
                    "ratio" if ratio else "money_vnd",
                    Decimal(str(group["value"])) if ratio else int(group["value"]),
                    role=role,  # type: ignore[arg-type]
                    metric=metric,
                    period=group_period(query.group_by, group["key"], code),
                    scope=group["key"] if query.group_by == "category" else scope_code,
                    source="ledger",
                )
            )
        if query.order_by == "amount_desc":
            facts.append(_ranking_fact(metric, "desc"))
        return ToolOutcome("ok", tuple(facts), "groups_truncated" if len(groups) > MAX_GROUP_FACTS else None)
    value = result["value"]
    if value is None:
        return ToolOutcome("no_data", note="no_ledger_rows")
    if query.category is not None:
        subject += f" cho {category_text(query.category)}"
    if ratio:
        return ToolOutcome(
            "ok",
            (
                ToolFact(
                    f"{subject} {period}", "ratio", Decimal(str(value)),
                    role=role, metric=metric, period=code, scope=scope_code, source="ledger",  # type: ignore[arg-type]
                ),
            ),
        )
    return ToolOutcome(
        "ok",
        (
            ToolFact(
                f"{subject} {period}", "money_vnd", int(value),
                role=role, metric=metric, period=code, scope=scope_code, source="ledger",  # type: ignore[arg-type]
            ),
        ),
    )


def _count_facts(result: dict[str, Any], query: SemanticQuery) -> ToolOutcome:
    period = period_label(
        date.fromisoformat(result["period"]["start_date"]), date.fromisoformat(result["period"]["end_date"])
    )
    scope = ""
    if query.category is not None:
        scope += f" {category_text(query.category)}"
    if query.direction is not None:
        scope += f" {_DIRECTION_TEXT[query.direction]}"
    if query.group_by is not None and result.get("groups"):
        facts = tuple(
            ToolFact(
                f"số giao dịch{scope} {_group_name(query.group_by, group['key'])}"
                + ("" if query.group_by in ("month", "date") else f" {period}"),
                "count",
                int(group["count"]),
            )
            for group in result["groups"][:MAX_GROUP_FACTS]
        )
        return ToolOutcome("ok", facts)
    return ToolOutcome("ok", (ToolFact(f"số giao dịch{scope} {period}", "count", int(result["count"])),))


def _list_facts(result: dict[str, Any]) -> ToolOutcome:
    period = period_label(
        date.fromisoformat(result["period"]["start_date"]), date.fromisoformat(result["period"]["end_date"])
    )
    facts = [ToolFact(f"tổng số giao dịch khớp bộ lọc {period}", "count", int(result["count"]))]
    for row in result["transactions"][:MAX_LIST_FACTS]:
        when = vn_date(date.fromisoformat(row["date"]))
        facts.append(
            ToolFact(
                f"giao dịch {_DIRECTION_TEXT[row['direction']]} {category_text(row['category'])} ngày {when}",
                "money_vnd",
                int(row["amount_vnd"]),
                role="income" if row["direction"] == "income" else "expense",
                metric="transaction_amount",
                period=row["date"],
                scope=row["category"],
                source="ledger",
            )
        )
    return ToolOutcome("ok", tuple(facts))


def _forecast_facts(result: dict[str, Any]) -> ToolOutcome:
    key = str(result["forecast_month"])
    month = month_text(key)
    return ToolOutcome(
        "ok",
        (
            ToolFact(
                f"thu nhập dự báo {month}", "money_vnd", int(result["predicted_income_vnd"]),
                role="income", metric="forecast_income", period=key, scope="all", source="forecast",
            ),
            ToolFact(
                f"chi tiêu dự báo {month}", "money_vnd", int(result["predicted_expense_vnd"]),
                role="expense", metric="forecast_expense", period=key, scope="all", source="forecast",
            ),
            ToolFact(
                f"dòng tiền ròng dự báo {month} (thu trừ chi, âm là thiếu hụt)", "money_vnd",
                int(result["predicted_net_vnd"]),
                role="net_cashflow", metric="forecast_net_cashflow", period=key, scope="all", source="forecast",
            ),
        ),
    )


def _counterparty_facts(result: dict[str, Any]) -> ToolOutcome:
    period = period_label(
        date.fromisoformat(result["period"]["start_date"]), date.fromisoformat(result["period"]["end_date"])
    )
    groups = result.get("groups") or []
    if not groups:
        return ToolOutcome("no_data", note="no_ledger_rows")
    cp_code = period_code(
        date.fromisoformat(result["period"]["start_date"]), date.fromisoformat(result["period"]["end_date"])
    )
    facts: list[ToolFact] = []
    for rank, group in enumerate(groups, start=1):
        facts.append(ToolFact(f"tên bên nhận xếp hạng {rank} theo số tiền chi {period}", "text", str(group["alias"])))
        facts.append(
            ToolFact(
                f"số tiền chi cho bên nhận xếp hạng {rank} {period}", "money_vnd", int(group["amount_vnd"]),
                role="expense", metric="counterparty_expense", period=cp_code, scope="all", source="ledger",
            )
        )
    return ToolOutcome("ok", tuple(facts))


# --- semantic_query: structured shape (semantic compiler) ------------------------------------

_LEGACY_FIELDS = (
    "operation",
    "start_date",
    "end_date",
    "category",
    "direction",
    "transaction_type",
    "group_by",
    "metric",
)
_STRUCTURED_FIELDS = ("metrics", "dimensions", "filters", "time_range")


class SemanticToolArguments(BaseModel):
    """Arguments of ``semantic_query``: the structured shape, or a legacy ``operation``.

    The structured shape (``metrics`` + ``time_range``) runs through the semantic compiler. The
    ``operation`` shape keeps ``list``, ``count``, ``top_counterparties``, ``forecast`` (and the
    older single-``metric`` form) on the typed query path. The two never mix.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    metrics: list[MetricName] | None = Field(default=None, min_length=1, max_length=3)
    dimensions: list[DimensionName] | None = Field(default=None, max_length=2)
    filters: QueryFilters | None = None
    time_range: ExplicitRange | RelativeRange | None = None
    order_by: OrderBy | str | None = None
    limit: int | None = Field(default=None, ge=1, le=20, strict=True)
    operation: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    category: str | None = None
    direction: str | None = None
    transaction_type: str | None = None
    group_by: str | None = None
    metric: str | None = None

    @model_validator(mode="after")
    def _one_shape(self) -> SemanticToolArguments:
        if self.operation is None:
            if any(getattr(self, name) is not None for name in _LEGACY_FIELDS):
                raise ValueError("fields of the operation shape need operation")
            if isinstance(self.order_by, str):
                raise ValueError("order_by must be an object with metric and direction")
            self.structured_query()
        else:
            if any(getattr(self, name) is not None for name in _STRUCTURED_FIELDS) or isinstance(
                self.order_by, OrderBy
            ):
                raise ValueError("the operation shape does not take structured fields")
            self.legacy_query()
        return self

    def structured_query(self) -> StructuredQuery:
        try:
            return StructuredQuery.model_validate(
                {
                    "metrics": self.metrics,
                    "dimensions": self.dimensions or [],
                    "filters": self.filters or QueryFilters(),
                    "time_range": self.time_range,
                    "order_by": self.order_by,
                    "limit": self.limit,
                }
            )
        except ValidationError as exc:
            raise ValueError("invalid structured query") from exc

    def legacy_query(self) -> SemanticQuery:
        fields = {
            name: getattr(self, name)
            for name in (*_LEGACY_FIELDS, "limit")
            if getattr(self, name) is not None
        }
        if isinstance(self.order_by, str):
            fields["order_by"] = self.order_by
        try:
            return SemanticQuery.model_validate(fields)
        except ValidationError as exc:
            raise ValueError("invalid semantic query") from exc


def _structured_name(dimension: str, key: str) -> str:
    if dimension == "direction":
        return f"chiều {semantic_defs.DIRECTION_LABELS_VI[key]}"
    if dimension == "transaction_type":
        return semantic_defs.TRANSACTION_TYPE_LABELS_VI.get(key, key)
    return _group_name(dimension, key)


def _structured_period(result: CompilerResult) -> str:
    if result.partial_period:
        return f"{period_label(result.period_start, result.period_end)} (đến ngày {vn_date(result.period_end)})"
    return period_label(result.period_start, result.period_end)


def _filter_text(query: StructuredQuery) -> str:
    text = ""
    active = query.filters.active()
    if "category" in active:
        text += " cho " + ", ".join(category_text(code) for code in active["category"])
    if "transaction_type" in active:
        text += " (loại: " + ", ".join(_structured_name("transaction_type", code) for code in active["transaction_type"]) + ")"
    if "direction" in active:
        text += " (" + ", ".join(_structured_name("direction", code) for code in active["direction"]) + ")"
    return text


def _structured_facts(result: CompilerResult, query: StructuredQuery) -> ToolOutcome:
    period = _structured_period(result)
    row_code = period_code(result.period_start, result.period_end)
    categories = query.filters.active().get("category", [])
    scope_code = categories[0] if len(categories) == 1 else "all"
    scope_text = _filter_text(query)
    grouped = bool(result.dimensions)
    by_row_period = not any(dimension in ("month", "date") for dimension in result.dimensions)
    facts: list[ToolFact] = []
    skipped_undefined = False
    for row in result.rows:
        if row.value is None:
            skipped_undefined = True
            continue
        name = " ".join(_structured_name(dim, row.group[dim]) for dim in result.dimensions)
        suffix = f" {name}" if grouped else ""
        if by_row_period:
            suffix += f" {period}"
        label = f"{semantic_defs.METRICS[row.metric].label_vi}{scope_text}{suffix}"
        meaning = {
            "role": metric_role(row.metric),
            "metric": row.metric,
            "period": group_period("month", row.group["month"], row_code)
            if "month" in row.group
            else group_period("date", row.group["date"], row_code)
            if "date" in row.group
            else row_code,
            "scope": row.group.get("category", scope_code),
            "source": "ledger",
        }
        if row.unit == "ratio":
            facts.append(ToolFact(label, "ratio", Decimal(row.value), **meaning))  # type: ignore[arg-type]
            continue
        facts.append(ToolFact(label, "money_vnd", int(row.value), **meaning))  # type: ignore[arg-type]
    if not facts:
        return ToolOutcome("no_data", note="no_ledger_rows")
    note = None
    if result.truncated or len(facts) > MAX_STRUCTURED_FACTS:
        note = "groups_truncated"
    elif result.partial_period:
        note = "partial_month"
    elif skipped_undefined:
        note = "undefined_ratio_skipped"
    kept = facts[:MAX_STRUCTURED_FACTS]
    if query.order_by is not None and grouped:
        kept.append(_ranking_fact(query.order_by.metric, query.order_by.direction))
    return ToolOutcome("ok", tuple(kept), note)


def semantic_query_handler(arguments: BaseModel, context: ToolContext) -> ToolOutcome:
    assert isinstance(arguments, SemanticToolArguments)
    if arguments.operation is None:
        structured = arguments.structured_query()
        with context.connection_factory() as connection:
            try:
                compiled = execute_structured_query(connection, context.session_id, context.snapshot_id, structured)
            except UnsupportedCombination:
                return ToolOutcome("invalid_arguments", note="unsupported_combination")
        return _structured_facts(compiled, structured)
    arguments = arguments.legacy_query()
    with context.connection_factory() as connection:
        result = execute_semantic_query(connection, context.session_id, context.snapshot_id, arguments)
    operation = result["operation"]
    if operation == "metric":
        return _metric_facts(result, arguments)
    if operation == "count":
        return _count_facts(result, arguments)
    if operation == "list":
        return _list_facts(result)
    if operation == "forecast":
        return _forecast_facts(result)
    return _counterparty_facts(result)


# --- get_financial_profile ------------------------------------------------------------------


def profile_handler(_arguments: BaseModel, context: ToolContext) -> ToolOutcome:
    with context.connection_factory() as connection:
        profile = load_profile(connection, context.session_id)
        profile_context = build_profile_context(connection, context.session_id, profile)
    if profile_context is None:
        return ToolOutcome("no_data", note="no_profile_context")
    assessment = profile_context["assessment"]
    basis_months = assessment.get("actual_basis_months") or []
    basis = f"theo {window_text(basis_months)}" if basis_months else "theo khoản định kỳ đã khai báo"
    net_worth = assessment["net_worth_vnd"]
    basis_source = "ledger" if basis_months else "profile_declared"
    basis_period = (
        period_code(date.fromisoformat(basis_months[0] + "-01"), date.fromisoformat(basis_months[-1] + "-01"))
        if basis_months
        else context.as_of.isoformat()[:7]
    )
    declared = "profile_declared"
    as_of_day = context.as_of.isoformat()
    facts = [
        ToolFact(
            "tài sản ròng hiện tại (âm là nợ nhiều hơn tài sản)",
            "money_vnd",
            net_worth,
            role="net_worth", metric="net_worth", period=as_of_day, scope="all", source=declared,
        ),
        ToolFact(
            "tổng dư nợ hiện tại", "money_vnd", assessment["total_debt_vnd"],
            role="debt", metric="total_debt", period=as_of_day, scope="all", source=declared,
        ),
        ToolFact(
            f"thu nhập trung bình mỗi tháng {basis}", "money_vnd", assessment["monthly_income_basis_vnd"],
            role="income", metric="total_income", period=basis_period, scope="all", source=basis_source,
        ),
        ToolFact(
            f"chi tiêu trung bình mỗi tháng {basis}", "money_vnd", assessment["monthly_expense_basis_vnd"],
            role="expense", metric="actual_expense", period=basis_period, scope="all", source=basis_source,
        ),
    ]
    covered = _months_text(assessment["reserve_months_covered"])
    if covered is not None:
        facts.append(
            ToolFact("quỹ dự phòng hiện đủ chi tiêu trong", "text", covered, role="reserve", metric="reserve_coverage", period=as_of_day, scope="all", source=declared)
        )
    facts.append(
        ToolFact(
            "mức quỹ dự phòng tham khảo",
            "text",
            f"{assessment['reserve_target_months']} tháng chi tiêu",
            role="reserve", metric="reserve_target_months", period=as_of_day, scope="all", source=declared,
        )
    )
    facts.append(
        ToolFact(
            "số tiền quỹ dự phòng tham khảo", "money_vnd", assessment["reserve_target_vnd"],
            role="reserve", metric="reserve_target", period=as_of_day, scope="all", source=declared,
        )
    )
    if assessment["reserve_gap_vnd"] > 0:
        facts.append(
            ToolFact(
                "số tiền quỹ dự phòng còn thiếu", "money_vnd", assessment["reserve_gap_vnd"],
                role="reserve", metric="reserve_gap", period=as_of_day, scope="all", source=declared,
            )
        )
    for index, goal in enumerate(profile["goals"][:MAX_GOAL_FACTS], start=1):
        facts.append(ToolFact(f"tên mục tiêu thứ {index}", "text", goal["name"], role="label"))
        facts.append(
            ToolFact(
                f"số tiền cần có của mục tiêu thứ {index}", "money_vnd", goal["target_vnd"],
                role="goal_amount", metric="goal_target", scope="goal", source=declared,
            )
        )
        facts.append(
            ToolFact(
                f"số tiền đã có cho mục tiêu thứ {index}", "money_vnd", goal["funded_vnd"],
                role="goal_amount", metric="goal_funded", scope="goal", source=declared,
            )
        )
        facts.append(ToolFact(f"hạn của mục tiêu thứ {index}", "date", date.fromisoformat(goal["deadline"])))
    return ToolOutcome("ok", tuple(facts), "basis_declared" if not basis_months else None)


# --- cashflow_stability ---------------------------------------------------------------------


class CashflowStabilityArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    months: int = Field(default=6, ge=2, le=12, strict=True)


def cashflow_stability_handler(arguments: BaseModel, context: ToolContext) -> ToolOutcome:
    assert isinstance(arguments, CashflowStabilityArguments)
    with context.connection_factory() as connection:
        series, _window = monthly_series(connection, context.session_id, arguments.months)
    stability = cashflow_stability(series)
    if stability["verdict"] == "insufficient_data":
        return ToolOutcome("no_data", note="not_enough_months")
    span = window_text([row["month"] for row in stability["months"]])
    avg_net = stability["avg_net_vnd"]
    months_keys = [row["month"] for row in stability["months"]]
    period = months_keys[0] if len(months_keys) == 1 else f"{months_keys[0]}..{months_keys[-1]}"
    meaning = {"period": period, "scope": "all", "source": "ledger"}
    facts = [
        ToolFact(
            f"thu nhập trung bình mỗi tháng ({span})", "money_vnd", stability["avg_income_vnd"],
            role="income", metric="total_income", **meaning,  # type: ignore[arg-type]
        ),
        ToolFact(
            f"chi tiêu trung bình mỗi tháng ({span})", "money_vnd", stability["avg_expense_vnd"],
            role="expense", metric="actual_expense", **meaning,  # type: ignore[arg-type]
        ),
        ToolFact(
            f"dòng tiền ròng trung bình mỗi tháng ({span}; âm là chi vượt thu)",
            "money_vnd",
            avg_net,
            role="net_cashflow", metric="net_cashflow", **meaning,  # type: ignore[arg-type]
        ),
        ToolFact("số tháng trọn vẹn đã xét", "count", stability["months_count"], role="months", metric="months_count"),
        ToolFact(
            f"số tháng chi vượt thu ({span})", "count", stability["shortfall_months"],
            role="months", metric="shortfall_months", **meaning,  # type: ignore[arg-type]
        ),
        ToolFact(
            f"chênh lệch thu nhập giữa tháng cao nhất và thấp nhất ({span})",
            "money_vnd",
            stability["income_swing_vnd"],
            role="other", metric="income_swing", **meaning,  # type: ignore[arg-type]
        ),
        ToolFact(
            f"chênh lệch chi tiêu giữa tháng cao nhất và thấp nhất ({span})",
            "money_vnd",
            stability["expense_swing_vnd"],
            role="other", metric="expense_swing", **meaning,  # type: ignore[arg-type]
        ),
        ToolFact(
            f"nhận định độ đều của dòng tiền ({span})", "text", _VERDICT_TEXT[stability["verdict"]],
            role="verdict", metric="cashflow_stability", period=period, scope="all", source="ledger",
        ),
        ToolFact(
            f"nhận định mức chi tiêu so với thu nhập ({span})", "text", _SPENDING_TEXT[stability["spending_level"]],
            role="verdict", metric="spending_level", period=period, scope="all", source="ledger",
        ),
    ]
    if stability["shortfall_months"] > 0:
        facts.append(ToolFact("tháng chi vượt thu nhiều nhất", "text", month_text(stability["worst_month"]), role="label"))
        facts.append(
            ToolFact(
                f"dòng tiền ròng của {month_text(stability['worst_month'])} (tháng yếu nhất, âm là chi vượt thu)",
                "money_vnd",
                stability["worst_net_vnd"],
                role="net_cashflow", metric="net_cashflow", period=stability["worst_month"], scope="all", source="ledger",
            )
        )
    if stability["expense_share_bp"] is not None:
        facts.append(
            ToolFact(
                f"tỷ lệ chi tiêu trên thu nhập ({span})", "ratio", _fraction(stability["expense_share_bp"]),
                role="expense_share", metric="expense_share", **meaning,  # type: ignore[arg-type]
            )
        )
        facts.append(
            ToolFact(
                f"tỷ lệ thu nhập còn lại để dành ({span})", "ratio", _fraction(stability["saving_share_bp"]),
                role="saving_share", metric="saving_share", **meaning,  # type: ignore[arg-type]
            )
        )
    return ToolOutcome("ok", tuple(facts))


_DESCRIPTION_INTRO = (
    "Tra sổ giao dịch của người dùng. Dạng chính: metrics (1-3), dimensions (0-2, để nhóm), filters, "
    "time_range, order_by, limit; máy chủ tự tính từng con số, không tự cộng trừ hay ước lượng."
)
_DESCRIPTION_RANGE = (
    "time_range là BẮT BUỘC với dạng chính (thiếu thì bị từ chối): {start_date, end_date} theo YYYY-MM-DD (tối đa 24 tháng, phải nằm trong khoảng đã có dữ liệu) "
    "hoặc {relative: current_month | previous_month | last_complete_months, months: 1-12 (chỉ cho "
    "last_complete_months)}. filters là danh sách giá trị cho category, direction, transaction_type. "
    "order_by = {metric, direction: asc|desc}, metric phải nằm trong metrics; limit 1-20; order_by và limit "
    "chỉ dùng khi có dimensions. Mỗi ô metric x nhóm là một fact; tháng chi vượt thu được báo là 'mức chi vượt thu'."
)
_DESCRIPTION_RECIPES = (
    "Cách dùng (luôn kèm time_range; không nêu kỳ thì dùng last_complete_months months 6): danh mục chi nhiều "
    "nhất = metrics [actual_expense], dimensions [category], time_range, order_by desc, limit 5. "
    "Tháng tiết kiệm nhiều nhất = metrics [net_cashflow], dimensions [month], time_range last_complete_months "
    "months 6, order_by desc, limit 1 (bỏ order_by và limit để xem mọi tháng, kể cả tháng chi vượt thu). So tháng này với tháng trước cho một "
    "danh mục = metrics [actual_expense], dimensions [month], filters {category: [...]}, time_range "
    "last_complete_months months 2. Tỷ lệ tiết kiệm chỉ nhóm theo month."
)
_DESCRIPTION_OPERATIONS = (
    "Các thao tác khác dùng operation (không kèm trường dạng chính): count (đếm giao dịch), list (giao dịch lớn "
    "nhất hoặc mới nhất), top_counterparties (bên nhận chi nhiều nhất), forecast (dự báo tháng sau, không cần "
    "tham số khác); count/list/top_counterparties cần start_date và end_date. Không tự cộng trừ số, hãy dùng tool compute."
)
SEMANTIC_QUERY_DESCRIPTION = (
    f"{_DESCRIPTION_INTRO}\n{semantic_defs.catalog_text()}\n{_DESCRIPTION_RANGE}"
    f"\n{_DESCRIPTION_RECIPES}\n{_DESCRIPTION_OPERATIONS}"
)

SEMANTIC_QUERY_SPEC = ToolSpec(
    name="semantic_query",
    kind="read",
    description=SEMANTIC_QUERY_DESCRIPTION,
    arguments=SemanticToolArguments,
    handler=semantic_query_handler,
)

PROFILE_SPEC = ToolSpec(
    name="get_financial_profile",
    kind="read",
    description=(
        "Lấy bức tranh tài chính tổng quát của người dùng: tài sản ròng, tổng nợ, thu và chi trung bình mỗi "
        "tháng, quỹ dự phòng đủ mấy tháng, các mục tiêu (tên, số tiền cần có, đã có, hạn). Dùng khi hỏi "
        "'tình hình tài chính của mình', mục tiêu hiện có hoặc cần bối cảnh trước khi tư vấn. Không có tham số."
    ),
    arguments=NoArguments,
    handler=profile_handler,
)

CASHFLOW_STABILITY_SPEC = ToolSpec(
    name="cashflow_stability",
    kind="read",
    description=(
        "Đánh giá dòng tiền các tháng trọn vẹn gần nhất có đều không: thu, chi, thặng dư trung bình, số tháng "
        "chi vượt thu, độ dao động, tỷ lệ chi tiêu trên thu nhập. Dùng cho câu hỏi 'dòng tiền có ổn định "
        "không', 'chi tiêu có quá tay không'. months từ 2 đến 12, mặc định 6."
    ),
    arguments=CashflowStabilityArguments,
    handler=cashflow_stability_handler,
)

SPECS = (SEMANTIC_QUERY_SPEC, PROFILE_SPEC, CASHFLOW_STABILITY_SPEC)
