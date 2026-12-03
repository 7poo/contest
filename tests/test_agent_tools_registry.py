"""Tool runtime (api-contract v0.16): strict schemas, never-raising execute, read-only handlers.

Business invariants checked here: the model cannot name a session or snapshot, a bad call never
reaches a handler, a stale snapshot is refused before and after a handler, no tool writes, a money
amount the user never said is refused, and every figure is a server-computed integer fact.
The standard demo profile is constant (income 20.000.000, expense 18.000.000 a month, balance
35.000.000, reserve 15.000.000, 8.000.000 of bills before the next salary), so figures are
computed by hand below.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from fintwin.agent.facts import Fact
from fintwin.agent.tools.base import ToolContext, ToolOutcome, ToolSpec
from fintwin.agent.tools.registry import ToolRegistry, default_registry
from fintwin.app import create_app
from fintwin.db_schema import drafts, plans, profile_context_drafts, scenarios, sessions
from pydantic import BaseModel, ConfigDict
from sqlalchemy import create_engine, func, select, update

AS_OF = date(2026, 11, 28)
ALL_TOOLS = (
    "semantic_query",
    "get_financial_profile",
    "cashflow_stability",
    "forecast_cashflow",
    "simulate_purchase",
    "compare_payment_options",
    "goal_funding",
    "simulate_scenario",
    "compute",
    "handoff",
)
USER_TEXT = "mua 25 triệu trả thẳng hay góp 6 tháng phí 1 triệu, bớt 500k, mục tiêu 25 triệu"


class Env:
    def __init__(self, tmp_path):
        url = f"sqlite+pysqlite:///{tmp_path / 'tools.db'}"
        api = TestClient(create_app(url))
        created = api.post("/demo/session", json={"profile_id": "standard"}).json()
        self.engine = create_engine(url)
        self.session_id = created["session_id"]
        self.snapshot_id = created["snapshot_id"]
        self.version = created["version"]

    @contextmanager
    def connect(self):
        with self.engine.connect() as connection:
            yield connection

    def context(self, user_text: str = USER_TEXT, prior_facts=None) -> ToolContext:
        return ToolContext(
            connection_factory=self.connect,
            session_id=self.session_id,
            snapshot_id=self.snapshot_id,
            base_version=self.version,
            as_of=AS_OF,
            user_text=user_text,
            prior_facts=prior_facts or {},
        )

    def write_counts(self) -> tuple[int, ...]:
        with self.engine.connect() as connection:
            return tuple(
                connection.execute(select(func.count()).select_from(table)).scalar_one()
                for table in (drafts, plans, scenarios, profile_context_drafts)
            )

    def make_stale(self) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                update(sessions).where(sessions.c.id == self.session_id).values(current_snapshot_id="other-snapshot")
            )


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    return Env(tmp_path_factory.mktemp("agent-tools"))


@pytest.fixture(scope="module")
def registry():
    return default_registry()


def _fact_map(outcome: ToolOutcome) -> dict[str, object]:
    return {fact.label: fact.value for fact in outcome.facts}


def _one(outcome: ToolOutcome, fragment: str):
    matches = [fact for fact in outcome.facts if fragment in fact.label]
    assert len(matches) == 1, (fragment, [fact.label for fact in outcome.facts])
    return matches[0]


# --- schemas ------------------------------------------------------------------------------------


def _objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object" or "properties" in node:
            yield node
        for value in node.values():
            yield from _objects(value)
    elif isinstance(node, list):
        for item in node:
            yield from _objects(item)


def _property_names(node) -> set[str]:
    return {name for obj in _objects(node) for name in obj.get("properties", {})}


def test_schemas_are_closed_function_tools_without_session_or_user_fields(registry):
    schemas = registry.schemas()
    json.dumps(schemas)  # serializable
    assert [schema["function"]["name"] for schema in schemas] == list(ALL_TOOLS)
    for schema in schemas:
        assert schema["type"] == "function"
        function = schema["function"]
        assert function["description"].strip()
        parameters = function["parameters"]
        assert parameters["type"] == "object"
        assert "$ref" not in json.dumps(parameters) and "$defs" not in json.dumps(parameters)
        for obj in _objects(parameters):
            assert obj["additionalProperties"] is False
        forbidden = {"session_id", "user_id", "snapshot_id", "turn_id", "token", "connection"}
        assert not forbidden & _property_names(parameters)


def test_specs_match_schemas_and_kinds(registry):
    kinds = {spec.name: spec.kind for spec in registry.specs()}
    assert kinds["compute"] == "compute" and kinds["handoff"] == "control"
    assert kinds["simulate_purchase"] == "simulate" and kinds["semantic_query"] == "read"
    assert set(kinds) == set(ALL_TOOLS)


# --- execute never raises and never runs a handler on a bad call ------------------------------


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    amount: int = 1


def _spy_registry(handler):
    spy = ToolRegistry()
    spy.register(ToolSpec("spy", "read", "spy", _Args, handler))
    return spy


@pytest.mark.parametrize(
    "arguments, note",
    [
        ({"session_id": "x"}, "unknown_field"),
        ({"amount": "1"}, "invalid_value"),
        ({"amount": 1.5}, "invalid_value"),
        (["amount"], "arguments_not_object"),
        (None, "arguments_not_object"),
        ("amount=1", "arguments_not_object"),
    ],
)
def test_bad_arguments_never_reach_the_handler(env, arguments, note):
    calls = []
    spy = _spy_registry(lambda args, ctx: calls.append(args) or ToolOutcome("ok"))
    outcome = spy.execute("spy", arguments, env.context())
    assert outcome.status == "invalid_arguments" and outcome.note == note
    assert calls == []


def test_unknown_tool_and_extra_session_field_on_real_tools(env, registry):
    assert registry.execute("drop_table", {}, env.context()).status == "unknown_tool"
    assert registry.execute("../semantic_query", {}, env.context()).status == "unknown_tool"
    outcome = registry.execute("cashflow_stability", {"months": 3, "session_id": env.session_id}, env.context())
    assert outcome.status == "invalid_arguments" and outcome.facts == ()
    outcome = registry.execute("get_financial_profile", {"user_id": "u1"}, env.context())
    assert outcome.status == "invalid_arguments"


def test_execute_never_raises_and_notes_hold_no_exception_text(env):
    def boom(args, ctx):
        raise RuntimeError("secret token 12345 leaked")

    outcome = _spy_registry(boom).execute("spy", {}, env.context())
    assert outcome == ToolOutcome("error", note="tool_failed")
    assert "secret" not in repr(outcome)


def test_domain_value_errors_become_invalid_arguments_without_text(env, registry):
    before_as_of = registry.execute("forecast_cashflow", {"horizon_date": "2026-01-01"}, env.context())
    assert before_as_of.status == "invalid_arguments" and before_as_of.note == "invalid_value"
    far = registry.execute("forecast_cashflow", {"horizon_date": "2040-01-01"}, env.context())
    assert far.status == "invalid_arguments" and far.note == "horizon_out_of_range"
    for bad_date in ("2026-1-5", "05/12/2026", "2026-12-05T00:00"):
        assert registry.execute("forecast_cashflow", {"horizon_date": bad_date}, env.context()).status == (
            "invalid_arguments"
        )
    no_fee = registry.execute(
        "simulate_purchase",
        {
            "amount_vnd": 25_000_000,
            "payment_type": "installment",
            "purchase_date": "2026-11-28",
            "horizon_date": "2027-03-31",
            "term_months": 6,
            "first_due_date": "2026-12-31",
        },
        env.context(),
    )
    assert no_fee.status == "invalid_arguments"  # a fee is never guessed


def test_uncovered_period_is_no_data(env, registry):
    outcome = registry.execute(
        "semantic_query",
        {"operation": "metric", "metric": "actual_expense", "start_date": "2030-01-01", "end_date": "2030-01-31"},
        env.context(),
    )
    assert outcome.status == "no_data" and outcome.note == "period_not_covered"


# --- snapshot freshness -------------------------------------------------------------------------


def test_stale_snapshot_is_refused_before_the_handler_runs(tmp_path):
    local = Env(tmp_path)
    local.make_stale()
    calls = []
    spy = _spy_registry(lambda args, ctx: calls.append(1) or ToolOutcome("ok"))
    assert spy.execute("spy", {}, local.context()) == ToolOutcome("error", note="stale_snapshot")
    assert calls == []
    for name, arguments in (("get_financial_profile", {}), ("cashflow_stability", {})):
        outcome = default_registry().execute(name, arguments, local.context())
        assert outcome.status == "error" and outcome.note == "stale_snapshot" and outcome.facts == ()


def test_snapshot_changing_during_the_handler_discards_its_result(tmp_path):
    local = Env(tmp_path)

    def handler(args, ctx):
        local.make_stale()
        return ToolOutcome("ok")

    outcome = _spy_registry(handler).execute("spy", {}, local.context())
    assert outcome == ToolOutcome("error", note="stale_snapshot")


# --- no tool writes -----------------------------------------------------------------------------


def _sample_calls():
    purchase = {
        "amount_vnd": 25_000_000,
        "payment_type": "cash",
        "purchase_date": "2026-11-28",
        "horizon_date": "2027-01-31",
    }
    installment = {
        "amount_vnd": 25_000_000,
        "payment_type": "installment",
        "purchase_date": "2026-11-28",
        "term_months": 6,
        "total_fees_vnd": 1_000_000,
        "first_due_date": "2026-12-31",
    }
    return [
        ("semantic_query", {"operation": "forecast"}),
        (
            "semantic_query",
            {
                "operation": "metric",
                "metric": "actual_expense",
                "group_by": "category",
                "order_by": "amount_desc",
                "limit": 3,
                "start_date": "2026-10-01",
                "end_date": "2026-10-31",
            },
        ),
        ("get_financial_profile", {}),
        ("cashflow_stability", {}),
        ("forecast_cashflow", {"horizon_date": "2027-02-28"}),
        ("simulate_purchase", purchase),
        (
            "compare_payment_options",
            {
                "horizon_date": "2027-03-31",
                "options": [{k: v for k, v in purchase.items() if k != "horizon_date"}, installment],
            },
        ),
        ("goal_funding", {"target_amount_vnd": 25_000_000, "target_months": 6}),
        (
            "simulate_scenario",
            {
                "adjustments": [{"category": "food", "change_bp": -2000}],
                "target_amount_vnd": 25_000_000,
            },
        ),
        ("handoff", {"flow": "purchase_draft", "reason": "người dùng muốn tạo bản nháp"}),
    ]


def test_no_tool_writes_any_row(tmp_path):
    local = Env(tmp_path)
    registry = default_registry()
    before = local.write_counts()
    for name, arguments in _sample_calls():
        outcome = registry.execute(name, arguments, local.context())
        assert outcome.status == "ok", (name, outcome)
    assert local.write_counts() == before


# --- facts are server figures with self-explanatory labels --------------------------------------


def test_every_fact_is_typed_and_labels_hold_no_free_text(env, registry):
    for name, arguments in _sample_calls():
        outcome = registry.execute(name, arguments, env.context())
        for fact in outcome.facts:
            assert fact.label.strip()
            if fact.kind in ("money_vnd", "count"):
                assert isinstance(fact.value, int) and not isinstance(fact.value, bool)
            if fact.kind == "ratio":
                assert isinstance(fact.value, (Decimal, float))
            if fact.kind != "text":
                assert "demo emergency top-up" not in fact.label  # a goal name is data, not label text
        assert outcome.note is None or not any(char.isdigit() for char in outcome.note)
    profile = registry.execute("get_financial_profile", {}, env.context())
    assert any(fact.kind == "text" and fact.value == "demo emergency top-up" for fact in profile.facts)


def test_semantic_query_ranks_categories_with_period_in_the_label(env, registry):
    outcome = registry.execute(
        "semantic_query",
        {
            "operation": "metric",
            "metric": "actual_expense",
            "group_by": "category",
            "order_by": "amount_desc",
            "limit": 3,
            "start_date": "2026-10-01",
            "end_date": "2026-10-31",
        },
        env.context(),
    )
    assert outcome.status == "ok"
    *rows, marker = outcome.facts
    assert [fact.value for fact in rows] == [5_000_000, 4_500_000, 3_500_000]
    assert all("tháng 10/2026" in fact.label for fact in rows)
    assert "nhà ở" in rows[0].label and "ăn uống" in rows[2].label
    assert marker.metric == "ranking"  # server-ranked, so the guard accepts "nhiều nhất"


def test_semantic_query_limit_and_order_stay_bounded(env, registry):
    base = {"operation": "metric", "metric": "actual_expense", "start_date": "2026-10-01", "end_date": "2026-10-31"}
    assert registry.execute("semantic_query", {**base, "group_by": "category", "limit": 21}, env.context()).status == (
        "invalid_arguments"
    )
    assert registry.execute("semantic_query", {**base, "order_by": "amount_desc"}, env.context()).status == (
        "invalid_arguments"
    )
    assert registry.execute("semantic_query", {**base, "limit": 3}, env.context()).status == "invalid_arguments"
    assert registry.execute(
        "semantic_query", {**base, "group_by": "category", "order_by": "date_desc"}, env.context()
    ).status == "invalid_arguments"
    one = registry.execute("semantic_query", {**base, "group_by": "category", "limit": 1}, env.context())
    assert len(one.facts) == 1


def test_semantic_query_metric_and_count_figures(env, registry):
    spend = registry.execute(
        "semantic_query",
        {"operation": "metric", "metric": "actual_expense", "start_date": "2026-10-01", "end_date": "2026-10-31"},
        env.context(),
    )
    assert [fact.value for fact in spend.facts] == [18_000_000]
    rate = registry.execute(
        "semantic_query",
        {"operation": "metric", "metric": "savings_rate", "start_date": "2026-10-01", "end_date": "2026-10-31"},
        env.context(),
    )
    assert rate.facts[0].kind == "ratio" and Decimal(str(rate.facts[0].value)) == Decimal("0.1")


def test_profile_figures_on_standard_demo(env, registry):
    outcome = registry.execute("get_financial_profile", {}, env.context())
    assert outcome.status == "ok"
    assert _one(outcome, "tài sản ròng").value == 75_000_000
    assert _one(outcome, "tổng dư nợ").value == 0
    assert _one(outcome, "thu nhập trung bình mỗi tháng").value == 20_000_000
    assert _one(outcome, "chi tiêu trung bình mỗi tháng").value == 18_000_000
    assert "08/2026" in _one(outcome, "thu nhập trung bình mỗi tháng").label
    assert _one(outcome, "số tiền quỹ dự phòng tham khảo").value == 3 * 18_000_000
    assert _one(outcome, "quỹ dự phòng còn thiếu").value == 3 * 18_000_000 - 15_000_000
    assert _one(outcome, "số tiền cần có của mục tiêu thứ 1").value == 20_000_000


def test_cashflow_stability_uses_whole_months_and_names_the_span(env, registry):
    outcome = registry.execute("cashflow_stability", {"months": 4}, env.context())
    assert outcome.status == "ok"
    assert _one(outcome, "dòng tiền ròng trung bình mỗi tháng").value == 2_000_000
    assert _one(outcome, "số tháng trọn vẹn đã xét").value == 4
    assert _one(outcome, "số tháng chi vượt thu").value == 0
    assert "07/2026 đến 10/2026" in _one(outcome, "thu nhập trung bình mỗi tháng").label
    assert Decimal(str(_one(outcome, "tỷ lệ chi tiêu trên thu nhập").value)) == Decimal("0.9")
    assert registry.execute("cashflow_stability", {"months": 1}, env.context()).status == "invalid_arguments"
    assert registry.execute("cashflow_stability", {"months": 13}, env.context()).status == "invalid_arguments"


def test_forecast_cashflow_finds_the_low_point(env, registry):
    outcome = registry.execute("forecast_cashflow", {"horizon_date": "2027-02-28"}, env.context())
    assert outcome.status == "ok"
    assert _one(outcome, "số dư dự kiến thấp nhất đến ngày").value == 27_000_000
    assert _one(outcome, "số dư dự kiến ngày 28/02/2027").value == 51_000_000
    # Balance never drops under the 15.000.000 reserve, so no "first date below reserve" fact.
    assert not [fact for fact in outcome.facts if "xuống dưới quỹ dự phòng" in fact.label]


def test_simulate_purchase_cash_breaks_the_reserve(env, registry):
    arguments = _sample_calls()[5][1]
    outcome = registry.execute("simulate_purchase", arguments, env.context())
    assert outcome.status == "ok"
    assert _one(outcome, "số dư thấp nhất đến ngày").value == 35_000_000 - 25_000_000 - 8_000_000
    assert _one(outcome, "có xuống dưới quỹ dự phòng").value == "có"
    assert _one(outcome, "mức thiếu so với quỹ dự phòng").value == 15_000_000 - 2_000_000
    assert _one(outcome, "tổng số tiền phải trả").value == 25_000_000
    assert _one(outcome, "tổng phí").value == 0


def test_compare_options_installment_keeps_the_reserve(env, registry):
    outcome = registry.execute("compare_payment_options", _sample_calls()[6][1], env.context())
    assert outcome.status == "ok"
    cash = _one(outcome, "tổng số tiền phải trả nếu chọn phương án 1")
    plan = _one(outcome, "tổng số tiền phải trả nếu chọn phương án 2")
    assert (cash.value, plan.value) == (25_000_000, 26_000_000)
    assert _one(outcome, "có xuống dưới quỹ dự phòng đến ngày 31/03/2027 nếu chọn phương án 1").value == "có"
    assert _one(outcome, "có xuống dưới quỹ dự phòng đến ngày 31/03/2027 nếu chọn phương án 2").value == "không"
    # 26.000.000 / 6 = 4.333.333,33: the remainder of 2 goes to the first two instalments.
    assert _one(outcome, "tiền trả mỗi kỳ đầu").value == 4_333_334
    assert _one(outcome, "số kỳ trả").value == 6


def test_goal_funding_months_from_capacity(env, registry):
    outcome = registry.execute("goal_funding", {"target_amount_vnd": 25_000_000, "target_months": 6}, env.context())
    assert outcome.status == "ok"
    assert _one(outcome, "tiền nhàn rỗi hiện có").value == 35_000_000 - 15_000_000
    assert _one(outcome, "số tiền còn phải gom thêm").value == 5_000_000
    assert _one(outcome, "số tháng gom đủ nếu để dành đều").value == 3  # ceil(5.000.000 / 2.000.000)
    assert _one(outcome, "số tiền cần để dành mỗi tháng để kịp hạn").value == 833_334  # ceil(5.000.000 / 6)
    assert _one(outcome, "kịp hạn mong muốn").value == "kịp"
    assert registry.execute("goal_funding", {"target_amount_vnd": 25_000_000, "target_months": 121}, env.context()
                            ).status == "invalid_arguments"


def test_simulate_scenario_on_ledger_averages(env, registry):
    outcome = registry.execute(
        "simulate_scenario",
        {
            "adjustments": [
                {"category": "food", "change_bp": -2000},
                {"label": "cà phê", "monthly_amount_vnd": 500_000, "direction": "expense"},
            ],
            "target_amount_vnd": 25_000_000,
        },
        env.context(),
    )
    assert outcome.status == "ok"
    values = _fact_map(outcome)
    assert _one(outcome, "chi tiêu mỗi tháng sau điều chỉnh").value == 18_000_000 - 700_000 + 500_000
    assert _one(outcome, "thiếu hụt mỗi tháng sau điều chỉnh").value == 2_200_000
    assert _one(outcome, "số tháng đạt mục tiêu trước điều chỉnh").value == 13  # ceil(25M / 2M)
    assert _one(outcome, "số tháng đạt mục tiêu sau điều chỉnh").value == 12  # ceil(25M / 2.2M)
    assert not any("cà phê" in label for label in values)  # free text never lands in a label
    # signed server-computed changes, role "change", so a draft may say "giảm"/"tăng" with evidence
    expense_change = _one(outcome, "thay đổi chi tiêu mỗi tháng do điều chỉnh")
    cashflow_change = _one(outcome, "thay đổi dòng tiền ròng mỗi tháng do điều chỉnh")
    assert expense_change.value == -700_000 + 500_000 and cashflow_change.value == -(-700_000 + 500_000)
    for fact in (expense_change, cashflow_change):
        assert fact.role == "change" and fact.source == "simulation" and fact.metric and fact.period


def test_simulate_scenario_rejects_malformed_adjustments(env, registry):
    context = env.context(user_text="")
    for adjustment in (
        {"category": "food"},
        {"category": "food", "change_bp": 10_001},
        {"category": "food", "change_bp": -100, "income_change_bp": 100},
        {"label": "x", "monthly_amount_vnd": 100},
        {},
    ):
        assert registry.execute("simulate_scenario", {"adjustments": [adjustment]}, context).status == (
            "invalid_arguments"
        )
    six = [{"income_change_bp": 100}] * 6
    assert registry.execute("simulate_scenario", {"adjustments": six}, context).status == "invalid_arguments"
    salary = registry.execute(
        "simulate_scenario", {"adjustments": [{"category": "salary", "change_bp": -500}]}, context
    )
    assert salary.status == "invalid_arguments" and salary.note == "unknown_category"


def test_simulate_scenario_with_a_deficit_has_no_months_to_target(env, registry):
    outcome = registry.execute(
        "simulate_scenario",
        {
            "adjustments": [{"label": "thuê thêm", "monthly_amount_vnd": 2_000_000, "direction": "expense"}],
            "target_amount_vnd": 10_000_000,
        },
        env.context(user_text="thêm 2 triệu mỗi tháng, cần 10 triệu"),
    )
    assert outcome.status == "ok" and outcome.note == "surplus_not_positive"
    assert _one(outcome, "thiếu hụt mỗi tháng sau điều chỉnh").value == 0
    assert not [fact for fact in outcome.facts if "số tháng đạt mục tiêu sau" in fact.label]


# --- amounts must come from the user ------------------------------------------------------------


def _purchase(amount, fees=None):
    arguments = {
        "amount_vnd": amount,
        "payment_type": "cash",
        "purchase_date": "2026-11-28",
        "horizon_date": "2027-01-31",
    }
    if fees is not None:
        arguments |= {
            "payment_type": "installment",
            "term_months": 6,
            "total_fees_vnd": fees,
            "first_due_date": "2026-12-31",
        }
    return arguments


def test_unsupported_amount_is_rejected_before_any_handler(env, registry):
    outcome = registry.execute("simulate_purchase", _purchase(30_000_000), env.context(user_text="mua 25 triệu"))
    assert outcome.status == "invalid_arguments" and outcome.note == "unsupported_amount"
    outcome = registry.execute("simulate_purchase", _purchase(25_000_000), env.context(user_text="mua cái laptop"))
    assert outcome.note == "unsupported_amount"
    outcome = registry.execute("goal_funding", {"target_amount_vnd": 7_000_000}, env.context(user_text="gom 70 triệu"))
    assert outcome.note == "unsupported_amount"
    outcome = registry.execute(
        "simulate_scenario",
        {"adjustments": [{"label": "x", "monthly_amount_vnd": 3_000_000, "direction": "expense"}]},
        env.context(user_text="thêm 2 triệu"),
    )
    assert outcome.note == "unsupported_amount"


def test_amount_may_come_from_the_text_or_a_prior_fact(env, registry):
    assert registry.execute("simulate_purchase", _purchase(25_000_000), env.context(user_text="mua 25 triệu")).status == "ok"
    assert registry.execute("simulate_purchase", _purchase(25_000_000), env.context(user_text="mua 25tr")).status == "ok"
    said_fee = env.context(user_text="trả góp 25 triệu, phí 1 triệu")
    assert registry.execute("simulate_purchase", _purchase(25_000_000, 1_000_000), said_fee).status == "ok"
    invented_fee = env.context(user_text="trả góp 25 triệu")
    assert registry.execute("simulate_purchase", _purchase(25_000_000, 1_000_000), invented_fee).note == (
        "unsupported_amount"
    )
    prior = {"f1": Fact("f1", "số tiền còn phải gom thêm", "money_vnd", 5_000_000)}
    from_fact = env.context(user_text="thế còn khoản đó thì sao", prior_facts=prior)
    assert registry.execute("simulate_purchase", _purchase(5_000_000), from_fact).status == "ok"
    assert registry.execute("simulate_purchase", _purchase(5_000_001), from_fact).note == "unsupported_amount"
    count_fact = {"f1": Fact("f1", "số giao dịch", "count", 5_000_000)}
    assert registry.execute(
        "simulate_purchase", _purchase(5_000_000), env.context(user_text="", prior_facts=count_fact)
    ).note == "unsupported_amount"


def test_read_tools_do_not_demand_amounts_in_the_text(env, registry):
    outcome = registry.execute("cashflow_stability", {}, env.context(user_text=""))
    assert outcome.status == "ok"


# --- compute ------------------------------------------------------------------------------------


def _facts(*rows):
    return {f"f{i}": Fact(f"f{i}", label, kind, value) for i, (label, kind, value) in enumerate(rows, start=1)}


def test_compute_difference_sum_and_labels(env, registry):
    prior = _facts(
        ("chi tiêu ăn uống tháng 10/2026", "money_vnd", 3_500_000),
        ("chi tiêu ăn uống tháng 09/2026", "money_vnd", 4_000_000),
        ("chi tiêu đi lại tháng 10/2026", "money_vnd", 1_200_000),
    )
    context = env.context(prior_facts=prior)
    diff = registry.execute("compute", {"op": "difference", "fact_ids": ["f1", "f2"]}, context)
    assert diff.status == "ok" and diff.facts[0].kind == "money_vnd" and diff.facts[0].value == -500_000
    assert "tháng 10/2026" in diff.facts[0].label and "tháng 09/2026" in diff.facts[0].label
    total = registry.execute("compute", {"op": "sum", "fact_ids": ["f1", "f2", "f3"]}, context)
    assert total.facts[0].value == 8_700_000


def test_compute_ratio_and_percent_change_are_exact(env, registry):
    prior = _facts(("a", "money_vnd", 3_000_000), ("b", "money_vnd", 4_000_000), ("c", "ratio", Decimal("0.25")))
    context = env.context(prior_facts=prior)
    share = registry.execute("compute", {"op": "ratio", "fact_ids": ["f1", "f2"]}, context).facts[0]
    assert share.kind == "ratio" and share.value == Decimal("0.75")
    change = registry.execute("compute", {"op": "percent_change", "fact_ids": ["f1", "f2"]}, context).facts[0]
    assert change.kind == "ratio" and change.value == Decimal("0.333333")  # 1/3, six places half up
    drop = registry.execute("compute", {"op": "percent_change", "fact_ids": ["f2", "f1"]}, context).facts[0]
    assert drop.value == Decimal("-0.25")


def test_compute_failure_modes(env, registry):
    prior = _facts(
        ("zero", "money_vnd", 0),
        ("some", "money_vnd", 5),
        ("count a", "count", 2),
        ("count b", "count", 5),
        ("when", "date", date(2026, 10, 1)),
        ("text", "text", "xin chào"),
    )
    context = env.context(prior_facts=prior)

    def run(op, *ids):
        return registry.execute("compute", {"op": op, "fact_ids": list(ids)}, context)

    assert run("ratio", "f2", "f1").status == "no_data" and run("ratio", "f2", "f1").note == "division_by_zero"
    assert run("percent_change", "f1", "f2").status == "no_data"
    assert run("difference", "f2", "f9").note == "unknown_fact_id"
    assert run("difference", "f1", "f3").note == "fact_kinds_differ"
    assert run("difference", "f5", "f5").note == "fact_kinds_differ"  # dates are not numbers
    assert run("sum", "f6", "f6").note == "fact_kinds_differ"
    assert run("difference", "f3", "f4").note == "negative_count_result"
    assert run("difference", "f4", "f3").facts[0].value == 3
    assert run("difference", "f1", "f2", "f1").note == "needs_two_facts"
    for bad in (["f1"], ["f1"] * 6, ["x1", "f1"], ["f1; drop", "f2"]):
        assert registry.execute("compute", {"op": "sum", "fact_ids": bad}, context).status == "invalid_arguments"
    assert registry.execute("compute", {"op": "multiply", "fact_ids": ["f1", "f2"]}, context).status == (
        "invalid_arguments"
    )


# --- handoff ------------------------------------------------------------------------------------


def test_handoff_is_a_control_tool_that_only_acknowledges(env, registry):
    ok = registry.execute("handoff", {"flow": "bill_split", "reason": "chia hóa đơn tối qua"}, env.context())
    assert ok == ToolOutcome("ok")
    for flow in ("planning", "purchase_draft", "profile_edit"):
        assert registry.execute("handoff", {"flow": flow, "reason": "r"}, env.context()).status == "ok"
    assert registry.execute("handoff", {"flow": "delete_everything", "reason": "r"}, env.context()).status == (
        "invalid_arguments"
    )
    assert registry.execute("handoff", {"flow": "planning"}, env.context()).note == "missing_field"


# --- net_cashflow per month ---------------------------------------------------------------------

NET_QUERY = {
    "operation": "metric",
    "metric": "net_cashflow",
    "group_by": "month",
    "start_date": "2026-08-01",
    "end_date": "2026-10-31",
}


def test_net_cashflow_by_month_is_income_minus_expense_per_month(env, registry):
    outcome = registry.execute("semantic_query", NET_QUERY, env.context())
    assert outcome.status == "ok"
    assert [(fact.label, fact.value) for fact in outcome.facts] == [
        ("dòng tiền ròng (thu trừ chi) tháng 08/2026", 2_000_000),
        ("dòng tiền ròng (thu trừ chi) tháng 09/2026", 2_000_000),
        ("dòng tiền ròng (thu trừ chi) tháng 10/2026", 2_000_000),
    ]
    ranked = registry.execute("semantic_query", {**NET_QUERY, "order_by": "amount_desc", "limit": 1}, env.context())
    top, marker = ranked.facts
    assert top.value == 2_000_000 and marker.metric == "ranking"


def test_negative_month_is_labelled_as_overspend_and_ranks_last(tmp_path):
    local = Env(tmp_path)
    registry = default_registry()
    with local.engine.begin() as connection:
        from fintwin.db_schema import ledger_transactions

        dataset_id = connection.execute(
            select(ledger_transactions.c.dataset_id).where(ledger_transactions.c.session_id == local.session_id)
        ).scalars().first()
        connection.execute(
            ledger_transactions.insert().values(
                id="00000000-0000-0000-0000-000000000001",
                session_id=local.session_id,
                dataset_id=dataset_id,
                row_key="test-extra-expense",
                transaction_date=date(2026, 9, 15),
                direction="expense",
                amount_vnd=5_000_000,
                category="shopping",
                label="extra",
            )
        )
    outcome = registry.execute("semantic_query", NET_QUERY, local.context())
    assert outcome.status == "ok"
    assert [(fact.label, fact.value) for fact in outcome.facts][1] == ("dòng tiền ròng (thu trừ chi) tháng 09/2026", -3_000_000)
    assert [fact.role for fact in outcome.facts] == ["net_cashflow"] * 3  # sign is kept, never abs()
    ranked = registry.execute("semantic_query", {**NET_QUERY, "order_by": "amount_desc"}, local.context())
    assert [fact.value for fact in ranked.facts if fact.kind == "money_vnd"] == [2_000_000, 2_000_000, -3_000_000]
    with local.connect() as connection:
        from fintwin.semantic.query import execute_semantic_query

        raw = execute_semantic_query(connection, local.session_id, local.snapshot_id, NET_QUERY)
    assert [group["value"] for group in raw["groups"]] == [2_000_000, -3_000_000, 2_000_000]
    assert raw["value"] == 1_000_000


def test_description_names_the_valid_grouping_combinations_and_savings_rate_stays_ungrouped(env, registry):
    description = next(s.description for s in registry.specs() if s.name == "semantic_query")
    # AC6: the description is generated from the semantic definitions and shows the structured recipes.
    for needle in ("net_cashflow", "dimensions [month]", "order_by", "savings_rate", "last_complete_months"):
        assert needle in description
    rate = registry.execute("semantic_query", {**NET_QUERY, "metric": "savings_rate"}, env.context())
    assert rate.status == "invalid_arguments"


# --- signed values and meaning (api-contract v0.16, "Fact có nghĩa, giữ dấu") --------------------


def _meaningful(*rows):
    """Prior facts as ``(label, kind, value, role, metric, period)`` rows."""
    return {
        f"f{i}": Fact(f"f{i}", label, kind, value, role=role, metric=metric, period=period, scope="all")
        for i, (label, kind, value, role, metric, period) in enumerate(rows, start=1)
    }


def test_every_money_and_ratio_fact_of_every_tool_has_a_role(env, registry):
    seen = 0
    for name, arguments in _sample_calls():
        outcome = registry.execute(name, arguments, env.context())
        for fact in outcome.facts:
            if fact.kind in ("money_vnd", "ratio"):
                seen += 1
                assert fact.role is not None, (name, fact.label)
    extra = [
        ("semantic_query", {"operation": "forecast"}),
        ("semantic_query", NET_QUERY),
        ("goal_funding", {"target_amount_vnd": 25_000_000, "target_months": 6}),
        ("cashflow_stability", {"months": 4}),
        ("get_financial_profile", {}),
    ]
    for name, arguments in extra:
        outcome = registry.execute(name, arguments, env.context())
        assert outcome.status == "ok", (name, outcome.note)
        for fact in outcome.facts:
            if fact.kind in ("money_vnd", "ratio"):
                seen += 1
                assert fact.role is not None, (name, fact.label)
    assert seen > 30


def test_a_negative_month_keeps_its_sign_and_sums_with_a_positive_month(env, registry):
    prior = _meaningful(
        ("dòng tiền ròng tháng 09/2026", "money_vnd", -1_000_000, "net_cashflow", "net_cashflow", "2026-09"),
        ("dòng tiền ròng tháng 10/2026", "money_vnd", 2_000_000, "net_cashflow", "net_cashflow", "2026-10"),
    )
    context = env.context(prior_facts=prior)
    total = registry.execute("compute", {"op": "sum", "fact_ids": ["f1", "f2"]}, context).facts[0]
    assert total.value == 1_000_000  # not 3.000.000: the shortfall month subtracts
    assert total.role == "net_cashflow" and total.metric == "net_cashflow" and total.source == "compute"
    assert total.period == "2026-09..2026-10"
    diff = registry.execute("compute", {"op": "difference", "fact_ids": ["f1", "f2"]}, context).facts[0]
    assert diff.value == -3_000_000 and diff.role == "change"
    pct = registry.execute("compute", {"op": "percent_change", "fact_ids": ["f1", "f2"]}, context).facts[0]
    assert pct.value > 0 and pct.role == "change"  # from a shortfall to a surplus is an improvement


def test_the_negative_net_month_fact_stays_negative_with_role_net_cashflow(tmp_path):
    local = Env(tmp_path)
    with local.engine.begin() as connection:
        from fintwin.db_schema import ledger_transactions

        dataset_id = connection.execute(
            select(ledger_transactions.c.dataset_id).where(ledger_transactions.c.session_id == local.session_id)
        ).scalars().first()
        connection.execute(
            ledger_transactions.insert().values(
                id="00000000-0000-0000-0000-000000000002",
                session_id=local.session_id,
                dataset_id=dataset_id,
                row_key="test-extra-expense-2",
                transaction_date=date(2026, 9, 15),
                direction="expense",
                amount_vnd=5_000_000,
                category="shopping",
                label="extra",
            )
        )
    outcome = default_registry().execute("semantic_query", NET_QUERY, local.context())
    september = [fact for fact in outcome.facts if fact.period == "2026-09"]
    assert len(september) == 1
    assert september[0].value == -3_000_000 and september[0].role == "net_cashflow"
    assert september[0].metric == "net_cashflow" and september[0].source == "ledger"
    assert "vượt thu" not in september[0].label


def test_a_deficit_scenario_keeps_a_negative_surplus(env, registry):
    outcome = registry.execute(
        "simulate_scenario",
        {
            "adjustments": [{"label": "thuê thêm", "monthly_amount_vnd": 5_000_000, "direction": "expense"}],
        },
        env.context(user_text="thêm 5 triệu mỗi tháng"),
    )
    after = _one(outcome, "thiếu hụt mỗi tháng sau điều chỉnh")
    assert after.value < 0 and after.role == "net_cashflow" and after.source == "simulation"


@pytest.mark.parametrize(
    ("op", "rows"),
    [
        ("sum", (("thu", 20_000_000, "income"), ("chi", 18_000_000, "expense"))),
        ("difference", (("chi", 18_000_000, "expense"), ("thu", 20_000_000, "income"))),
        ("difference", (("số dư", 5_000_000, "balance"), ("nợ", 2_000_000, "debt"))),
    ],
)
def test_compute_refuses_to_sum_or_subtract_facts_of_different_roles(env, registry, op, rows):
    prior = _meaningful(*((label, "money_vnd", value, role, None, None) for label, value, role in rows))
    outcome = registry.execute("compute", {"op": op, "fact_ids": ["f1", "f2"]}, env.context(prior_facts=prior))
    assert outcome.status == "invalid_arguments" and outcome.note == "incompatible_roles"


def test_income_minus_expense_is_a_signed_net_cashflow(env, registry):
    prior = _meaningful(
        ("thu", "money_vnd", 18_000_000, "income", None, "2026-10"),
        ("chi", "money_vnd", 20_000_000, "expense", None, "2026-10"),
    )
    outcome = registry.execute("compute", {"op": "difference", "fact_ids": ["f1", "f2"]}, env.context(prior_facts=prior))
    (net,) = outcome.facts
    assert (net.value, net.role) == (-2_000_000, "net_cashflow")


def test_compute_ratio_crosses_roles_and_names_a_defined_pair(env, registry):
    prior = _meaningful(
        ("chi", "money_vnd", 18_000_000, "expense", "actual_expense", "2026-10"),
        ("thu", "money_vnd", 20_000_000, "income", "total_income", "2026-10"),
    )
    context = env.context(prior_facts=prior)
    share = registry.execute("compute", {"op": "ratio", "fact_ids": ["f1", "f2"]}, context).facts[0]
    assert share.role == "expense_share" and share.value == Decimal("0.9")
    inverse = registry.execute("compute", {"op": "ratio", "fact_ids": ["f2", "f1"]}, context).facts[0]
    assert inverse.role == "other"
