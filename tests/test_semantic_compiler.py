"""Semantic compiler (AC6): strict schema, mandatory scope injection, bound parameters, periods.

Business invariants checked here: a model can name neither a session nor a dataset, the scope
predicate always comes from the server, every model-chosen value reaches SQL only as a bound
parameter, relative periods resolve against the snapshot's as-of date, and an empty month is a
real zero rather than a missing row.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from fintwin.agent.insights import METRIC_LABELS
from fintwin.agent.read_tools import LedgerPeriodNotCovered
from fintwin.agent.tools.base import ToolContext
from fintwin.agent.tools.registry import default_registry
from fintwin.app import create_app
from fintwin.semantic import definitions as defs
from fintwin.semantic.compiler import (
    QueryScope,
    StructuredQuery,
    UnsupportedCombination,
    build_scope,
    compile_query,
    execute,
    resolve_time_range,
)
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql, sqlite

RANGE = {"start_date": "2026-09-01", "end_date": "2026-10-31"}


class Env:
    def __init__(self, tmp_path, count=2, variant="classic"):
        self.url = f"sqlite+pysqlite:///{tmp_path / 'compiler.db'}"
        api = TestClient(create_app(self.url))
        self.engine = create_engine(self.url)
        self.sessions = [
            api.post("/demo/session", json={"profile_id": profile, "ledger_variant": variant}).json()
            for profile in ("standard", "tight_budget", "steady_salary", "variable_income")[:count]
        ]

    def run(self, index, **query):
        session = self.sessions[index]
        with self.engine.connect() as connection:
            scope = build_scope(connection, session_id=session["session_id"], snapshot_id=session["snapshot_id"])
            return execute(StructuredQuery.model_validate(query), scope, connection)

    def scope(self, index) -> QueryScope:
        session = self.sessions[index]
        with self.engine.connect() as connection:
            return build_scope(connection, session_id=session["session_id"], snapshot_id=session["snapshot_id"])

    @contextmanager
    def connect(self):
        with self.engine.connect() as connection:
            yield connection

    def tool_context(self, index=0) -> ToolContext:
        session = self.sessions[index]
        return ToolContext(
            connection_factory=self.connect,
            session_id=session["session_id"],
            snapshot_id=session["snapshot_id"],
            base_version=session["version"],
            as_of=self.scope(index).as_of,
            user_text="",
            prior_facts={},
        )


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    return Env(tmp_path_factory.mktemp("compiler"))


def _flatten(values):
    flat: list = []
    for value in values:
        flat.extend(value if isinstance(value, list) else [value])
    return flat


def _fake_scope(**overrides) -> QueryScope:
    values = {
        "session_id": "session-1",
        "snapshot_id": "snapshot-1",
        "dataset_id": "dataset-1",
        "as_of": date(2026, 12, 3),
        "dataset_as_of": date(2026, 12, 3),
        "history_start": date(2025, 1, 1),
        "covered_end": date(2026, 11, 30),
    }
    return QueryScope(**{**values, **overrides})


# --- strict schema ------------------------------------------------------------------------------


def _bad(**overrides):
    base = {"metrics": ["actual_expense"], "time_range": RANGE}
    with pytest.raises(ValidationError):
        StructuredQuery.model_validate({**base, **overrides})


def test_schema_rejects_identity_fields_unknown_names_and_bad_shapes():
    assert StructuredQuery.model_validate({"metrics": ["actual_expense"], "time_range": RANGE})
    for identity in ("session_id", "user_id", "dataset_id", "snapshot_id", "sql", "extra"):
        _bad(**{identity: "x"})
    _bad(metrics=["no_such_metric"])
    _bad(metrics=[])
    _bad(metrics=["actual_expense", "total_income", "net_cashflow", "cash_outflow"])
    _bad(metrics=["actual_expense", "actual_expense"])
    _bad(dimensions=["counterparty"])
    _bad(dimensions=["month", "category", "date"])
    _bad(dimensions=["month", "month"])
    _bad(dimensions=["month"], order_by={"metric": "total_income"})  # not a selected metric
    _bad(dimensions=["month"], order_by={"metric": "actual_expense", "direction": "up"})
    _bad(dimensions=["month"], limit=0)
    _bad(dimensions=["month"], limit=21)
    _bad(dimensions=["month"], limit="3")
    _bad(filters={"category": ["not_a_category"]})
    _bad(filters={"category": []})
    _bad(filters={"owner": ["me"]})
    _bad(time_range={"start_date": "2026-10-31", "end_date": "2026-10-01"})
    _bad(time_range={"start_date": "2026-1-01", "end_date": "2026-10-01"})
    _bad(time_range={"start_date": "2024-01-01", "end_date": "2026-01-31"})  # 25 calendar months
    _bad(time_range={"relative": "current_month", "months": 2})
    _bad(time_range={"relative": "last_complete_months", "months": 13})
    _bad(time_range={"relative": "last_complete_months", "months": 0})
    _bad(time_range={"relative": "next_month"})
    _bad(time_range={"relative": "previous_month", "start_date": "2026-09-01"})
    assert StructuredQuery.model_validate(
        {"metrics": ["actual_expense"], "time_range": {"start_date": "2025-01-01", "end_date": "2026-12-31"}}
    )  # exactly 24 calendar months


def test_unsupported_combinations_are_named_by_the_definitions():
    def check(**query):
        parsed = StructuredQuery.model_validate({"metrics": ["actual_expense"], "time_range": RANGE, **query})
        with pytest.raises(UnsupportedCombination):
            compile_query(parsed, _fake_scope())

    check(metrics=["savings_rate"], dimensions=["category"])
    check(metrics=["savings_rate"], filters={"category": ["food"]})
    check(metrics=["actual_expense", "savings_rate"], dimensions=["date"])
    check(dimensions=["direction"])  # a refund is income-direction but nets expense
    check(filters={"direction": ["expense"]})
    check(order_by={"metric": "actual_expense"})  # nothing to order without a dimension
    check(limit=3)


def test_definitions_declare_every_dimension_each_metric_allows():
    assert set(defs.METRICS) == {"total_income", "actual_expense", "cash_outflow", "net_cashflow", "savings_rate"}
    for definition in defs.METRICS.values():
        assert set(definition.dimensions) <= set(defs.DIMENSIONS)
        assert set(definition.filters) <= set(defs.FILTER_NAMES)
        assert bool(definition.rules) != bool(definition.derived)  # base metric XOR derived
    assert "counterparty" not in defs.DIMENSIONS
    assert {name: defs.METRICS[name].label_vi for name in METRIC_LABELS} == METRIC_LABELS
    catalog = defs.structured_catalog()
    assert catalog["metrics"]["actual_expense"]["contributions"] == [
        "+ expense (trừ phần phải thu từ chia bill)",
        "- refund",
    ]
    assert all(name in defs.catalog_text() for name in defs.METRICS)


def test_catalog_is_generated_from_definitions_and_covers_the_registry():
    from fintwin.semantic import registry
    from fintwin.semantic.graph import semantic_catalog

    catalog = semantic_catalog()
    assert catalog["structured_query"] == defs.structured_catalog()
    assert set(defs.METRICS) == set(registry._METRICS)  # a new registry metric needs a definition
    for metric in registry._METRICS:
        for group_by in ("date", "category", "month"):
            try:
                registry._validate_request(metric, {}, "2026-01-01:2026-01-31", None, "ledger", "v2", group_by)
            except registry.SemanticLayerError:
                continue
            assert group_by in defs.METRICS[metric].dimensions  # compiler is a superset of the registry
    assert set(defs.CATEGORY_CODES) == set(registry._LEDGER_CATEGORIES)


# --- scope injection and bound parameters --------------------------------------------------------


def test_each_session_sees_only_its_own_rows_for_an_identical_query(env):
    query = {"metrics": ["total_income", "actual_expense"], "dimensions": ["category"], "time_range": RANGE}
    first, second = env.run(0, **query), env.run(1, **query)
    assert first.rows and second.rows
    assert [(r.metric, tuple(r.group.items()), r.value) for r in first.rows] != [
        (r.metric, tuple(r.group.items()), r.value) for r in second.rows
    ]
    # Pointing a session's scope at the other session's snapshot is refused, not silently served.
    other = env.sessions[1]
    with env.engine.connect() as connection, pytest.raises(Exception, match="snapshot"):
        build_scope(connection, session_id=env.sessions[0]["session_id"], snapshot_id=other["snapshot_id"])


def test_scope_predicate_always_comes_from_the_server_scope(env):
    scope_a, scope_b = env.scope(0), env.scope(1)
    query = StructuredQuery.model_validate(
        {"metrics": ["actual_expense"], "dimensions": ["month"], "time_range": RANGE}
    )
    params_a = compile_query(query, scope_a).statement.compile(dialect=sqlite.dialect()).params
    params_b = compile_query(query, scope_b).statement.compile(dialect=sqlite.dialect()).params
    assert scope_a.session_id in params_a.values() and scope_a.dataset_id in params_a.values()
    assert scope_a.session_id not in params_b.values() and scope_b.session_id in params_b.values()
    # Both halves of the row source (seed rows and confirmed reconciliation rows) are scoped.
    assert list(params_a.values()).count(scope_a.session_id) == 2  # seed rows and overlay rows
    assert list(params_a.values()).count(scope_a.dataset_id) == 2


def test_compiled_sql_binds_every_model_chosen_value(env):
    scope = env.scope(0)
    query = StructuredQuery.model_validate(
        {
            "metrics": ["actual_expense", "cash_outflow"],
            "dimensions": ["category", "month"],
            "filters": {"category": ["food", "housing"], "transaction_type": ["expense", "refund"]},
            "time_range": {"start_date": "2026-09-05", "end_date": "2026-10-06"},
            "order_by": {"metric": "cash_outflow", "direction": "asc"},
            "limit": 7,
        }
    )
    for dialect in (sqlite.dialect(), postgresql.dialect()):
        compiled = compile_query(query, scope).statement.compile(dialect=dialect)
        sql = str(compiled)
        values = _flatten(compiled.params.values())
        for literal in ("food", "housing", "refund", "2026-09-05", scope.session_id, scope.dataset_id):
            assert literal not in sql
        for expected in ("food", "housing", "refund", scope.session_id, scope.dataset_id, date(2026, 9, 5), date(2026, 10, 6), 7):
            assert expected in values, expected
        assert "LIMIT" in sql and "GROUP BY" in sql and "ORDER BY" in sql and "SUM(CASE" in sql.upper()
    assert "to_char" in str(compile_query(query, scope).statement.compile(dialect=postgresql.dialect()))
    assert "substr(CAST" in str(compile_query(query, scope).statement.compile(dialect=sqlite.dialect()))


# --- periods ---------------------------------------------------------------------------------


def test_relative_periods_resolve_against_the_snapshot_as_of():
    scope = _fake_scope(as_of=date(2026, 12, 3), covered_end=date(2026, 11, 30))

    def resolve(**time_range):
        return resolve_time_range(StructuredQuery.model_validate({"metrics": ["total_income"], "time_range": time_range}).time_range, scope)

    assert resolve(relative="previous_month") == (date(2026, 11, 1), date(2026, 11, 30), False)
    assert resolve(relative="last_complete_months", months=3) == (date(2026, 9, 1), date(2026, 11, 30), False)
    assert resolve(relative="last_complete_months") == (date(2026, 11, 1), date(2026, 11, 30), False)
    assert resolve(relative="last_complete_months", months=12)[0] == date(2025, 12, 1)
    assert resolve(relative="current_month") == (date(2026, 12, 1), date(2026, 12, 1), True)
    january = _fake_scope(as_of=date(2027, 1, 15), covered_end=date(2027, 1, 14))
    assert resolve_time_range(
        StructuredQuery.model_validate(
            {"metrics": ["total_income"], "time_range": {"relative": "previous_month"}}
        ).time_range,
        january,
    ) == (date(2026, 12, 1), date(2026, 12, 31), False)
    partial = _fake_scope(as_of=date(2026, 11, 28), covered_end=date(2026, 11, 27))
    assert resolve_time_range(
        StructuredQuery.model_validate({"metrics": ["total_income"], "time_range": {"relative": "current_month"}}).time_range,
        partial,
    ) == (date(2026, 11, 1), date(2026, 11, 27), True)


def test_relative_range_equals_the_explicit_range_it_resolves_to(env):
    scope = env.scope(0)
    start, end, _ = resolve_time_range(
        StructuredQuery.model_validate(
            {"metrics": ["actual_expense"], "time_range": {"relative": "last_complete_months", "months": 3}}
        ).time_range,
        scope,
    )
    relative = env.run(0, metrics=["actual_expense"], dimensions=["month"], time_range={"relative": "last_complete_months", "months": 3})
    explicit = env.run(
        0,
        metrics=["actual_expense"],
        dimensions=["month"],
        time_range={"start_date": start.isoformat(), "end_date": end.isoformat()},
    )
    assert relative.rows == explicit.rows and len(relative.rows) == 3
    assert (relative.period_start, relative.period_end) == (start, end)


def test_period_outside_the_ledger_is_not_covered(env):
    for time_range in (
        {"start_date": "2030-01-01", "end_date": "2030-01-31"},
        {"start_date": "2010-01-01", "end_date": "2010-01-31"},
        {"relative": "current_month"} if env.scope(0).as_of.replace(day=1) > env.scope(0).covered_end else RANGE | {"end_date": "2030-01-31"},
    ):
        with pytest.raises(LedgerPeriodNotCovered):
            env.run(0, metrics=["actual_expense"], time_range=time_range)


# --- order, limit, zero-fill ---------------------------------------------------------------------


def test_order_limit_and_tie_break(env):
    ranked = env.run(
        0,
        metrics=["actual_expense"],
        dimensions=["category"],
        time_range=RANGE,
        order_by={"metric": "actual_expense", "direction": "desc"},
        limit=3,
    )
    values = [row.value for row in ranked.rows]
    assert len(values) == 3 and values == sorted(values, reverse=True)
    everything = env.run(0, metrics=["actual_expense"], dimensions=["category"], time_range=RANGE)
    assert [row.group["category"] for row in everything.rows] == sorted(row.group["category"] for row in everything.rows)
    top = sorted((-row.value, row.group["category"]) for row in everything.rows)[:3]
    assert [(-row.value, row.group["category"]) for row in ranked.rows] == top
    ascending = env.run(
        0,
        metrics=["actual_expense"],
        dimensions=["category"],
        time_range=RANGE,
        order_by={"metric": "actual_expense", "direction": "asc"},
        limit=2,
    )
    assert [row.value for row in ascending.rows] == sorted(row.value for row in everything.rows)[:2]
    two_metrics = env.run(
        0,
        metrics=["total_income", "actual_expense"],
        dimensions=["month"],
        time_range=RANGE,
        limit=1,
        order_by={"metric": "total_income"},
    )
    assert [row.metric for row in two_metrics.rows] == ["total_income", "actual_expense"]
    assert len({row.group["month"] for row in two_metrics.rows}) == 1


def test_empty_months_are_zero_filled_and_rank_after_the_fill(env):
    refunds_only = env.run(
        0,
        metrics=["actual_expense"],
        dimensions=["month"],
        filters={"transaction_type": ["refund"]},
        time_range=RANGE,
    )
    assert [(row.group["month"], row.value) for row in refunds_only.rows] == [("2026-09", 0), ("2026-10", 0)]
    best = env.run(
        0,
        metrics=["actual_expense"],
        dimensions=["month"],
        filters={"transaction_type": ["refund"]},
        time_range=RANGE,
        order_by={"metric": "actual_expense", "direction": "desc"},
        limit=1,
    )
    assert [row.group["month"] for row in best.rows] == ["2026-09"]  # tie on 0 breaks by month key


def test_savings_rate_is_a_decimal_formula_over_aggregated_metrics(env):
    got = env.run(0, metrics=["savings_rate", "total_income", "actual_expense"], dimensions=["month"], time_range=RANGE)
    by_month: dict[str, dict[str, object]] = {}
    for row in got.rows:
        by_month.setdefault(row.group["month"], {})[row.metric] = row.value
    for values in by_month.values():
        income, expense = values["total_income"], values["actual_expense"]
        assert isinstance(values["savings_rate"], Decimal)
        assert values["savings_rate"] == (Decimal(income - expense) / Decimal(income))
    ranked = env.run(
        0,
        metrics=["savings_rate"],
        dimensions=["month"],
        time_range=RANGE,
        order_by={"metric": "savings_rate", "direction": "desc"},
        limit=1,
    )
    assert len(ranked.rows) == 1
    income_free = env.run(0, metrics=["savings_rate"], filters={}, time_range=RANGE)
    assert isinstance(income_free.rows[0].value, Decimal)


def test_provenance_and_integer_money(env):
    got = env.run(0, metrics=["net_cashflow"], time_range=RANGE)
    assert type(got.rows[0].value) is int and got.rows[0].unit == "vnd"
    assert got.provenance["basis"] == "synthetic" and got.provenance["history_scope"] == "seed_only"
    assert got.period_start == date(2026, 9, 1) and not got.partial_period


# --- the agent tool ------------------------------------------------------------------------------


def _facts(outcome):
    return [(fact.label, fact.kind, fact.value) for fact in outcome.facts]


def test_tool_runs_the_structured_shape_through_the_compiler(env):
    registry = default_registry()
    context = env.tool_context(0)
    outcome = registry.execute(
        "semantic_query",
        {
            "metrics": ["actual_expense"],
            "dimensions": ["category"],
            "time_range": {"start_date": "2026-10-01", "end_date": "2026-10-31"},
            "order_by": {"metric": "actual_expense", "direction": "desc"},
            "limit": 3,
        },
        context,
    )
    assert outcome.status == "ok"
    *rows, ranking = outcome.facts
    assert [fact.value for fact in rows] == [5_000_000, 4_500_000, 3_500_000]
    assert all("tháng 10/2026" in fact.label and fact.kind == "money_vnd" for fact in rows)
    assert "nhà ở" in rows[0].label
    # The server ranked the rows; this marker is what lets the guard accept "nhiều nhất" for limit 1.
    assert (ranking.kind, ranking.metric, ranking.role) == ("text", "ranking", "label")
    assert "từ cao xuống thấp" in ranking.value
    legacy = registry.execute(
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
        context,
    )
    assert _facts(outcome) == _facts(legacy)  # same figures and the same label style as the old path


def test_tool_labels_months_net_cashflow_and_ratio(env):
    registry = default_registry()
    context = env.tool_context(0)
    net = registry.execute(
        "semantic_query",
        {"metrics": ["net_cashflow"], "dimensions": ["month"], "time_range": {"start_date": "2026-08-01", "end_date": "2026-10-31"}},
        context,
    )
    assert [(fact.label, fact.value) for fact in net.facts] == [
        ("dòng tiền ròng (thu trừ chi) tháng 08/2026", 2_000_000),
        ("dòng tiền ròng (thu trừ chi) tháng 09/2026", 2_000_000),
        ("dòng tiền ròng (thu trừ chi) tháng 10/2026", 2_000_000),
    ]
    rate = registry.execute(
        "semantic_query",
        {"metrics": ["savings_rate"], "time_range": {"relative": "previous_month"}},
        context,
    )
    assert rate.status == "ok" and rate.facts[0].kind == "ratio"
    assert Decimal(str(rate.facts[0].value)) == Decimal("0.1")
    both = registry.execute(
        "semantic_query",
        {"metrics": ["total_income", "actual_expense"], "time_range": {"relative": "last_complete_months", "months": 2}},
        context,
    )
    assert [fact.value for fact in both.facts] == [40_000_000, 36_000_000]
    assert all("giai đoạn từ" in fact.label for fact in both.facts)


def test_tool_error_notes_and_closed_schema(env):
    registry = default_registry()
    context = env.tool_context(0)
    base = {"metrics": ["savings_rate"], "dimensions": ["category"], "time_range": RANGE}
    outcome = registry.execute("semantic_query", base, context)
    assert (outcome.status, outcome.note) == ("invalid_arguments", "unsupported_combination")
    outcome = registry.execute(
        "semantic_query",
        {"metrics": ["actual_expense"], "time_range": {"start_date": "2030-01-01", "end_date": "2030-01-31"}},
        context,
    )
    assert (outcome.status, outcome.note) == ("no_data", "period_not_covered")
    for bad in (
        {"metrics": ["actual_expense"], "time_range": RANGE, "session_id": "someone-else"},
        {"metrics": ["bogus"], "time_range": RANGE},
        {"metrics": ["actual_expense"], "time_range": RANGE, "operation": "metric", "metric": "actual_expense"},
        {"metrics": ["actual_expense"]},
        {"time_range": RANGE},
        {"metrics": ["actual_expense"], "time_range": RANGE, "order_by": "amount_desc"},
    ):
        assert registry.execute("semantic_query", bad, context).status == "invalid_arguments", bad
    assert registry.execute(
        "semantic_query", {"metrics": ["actual_expense"], "time_range": RANGE, "session_id": "x"}, context
    ).note == "unknown_field"


def test_tool_description_is_generated_from_the_definitions():
    description = next(spec.description for spec in default_registry().specs() if spec.name == "semantic_query")
    assert defs.catalog_text() in description
    for recipe in ("order_by", "limit", "month", "last_complete_months"):
        assert recipe in description
