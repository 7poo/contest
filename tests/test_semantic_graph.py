"""The planner catalog stays aligned with the typed ledger registry."""

import json

from fintwin.db_schema import SUPPORTED_LEDGER_TRANSACTION_TYPES
from fintwin.semantic.graph import semantic_catalog, semantic_planner_catalog
from fintwin.semantic.registry import (
    _LEDGER_CATEGORIES,
    _METRICS,
    InvalidGroupingError,
    UnknownFilterError,
    _validate_request,
)


def test_semantic_catalog_is_json_serializable_and_describes_ledger_grain():
    catalog = semantic_catalog()

    assert json.loads(json.dumps(catalog)) == catalog
    assert catalog["catalog_version"] == "2"
    assert catalog["grain"] == {
        "entity": "ledger_transaction",
        "table": "ledger_transactions",
        "description": "One row is one dated cash movement in a session's ledger.",
        "storage_primary_key": ["id"],
        "business_key": ["dataset_id", "row_key"],
        "scope_keys": ["session_id", "dataset_id"],
        "amount": {
            "field": "amount_vnd",
            "unit": "VND",
            "integer": True,
            "stored_positive": True,
            "sign_source": "direction",
        },
    }
    assert catalog["dimensions"]["date"]["field"] == "transaction_date"
    assert catalog["dimensions"]["date"]["timezone"] == "Asia/Ho_Chi_Minh"
    assert catalog["dimensions"]["category"]["values"] == sorted(_LEDGER_CATEGORIES)
    assert catalog["dimensions"]["direction"]["values"] == ["expense", "income"]
    assert catalog["dimensions"]["transaction_type"]["physical_column"] is False
    assert catalog["dimensions"]["transaction_type"]["values"] == sorted(
        SUPPORTED_LEDGER_TRANSACTION_TYPES
    )
    assert catalog["domains"]["ledger"]["grain"] == catalog["grain"]
    assert "Count each movement row" in catalog["domains"]["ledger"]["measures"]["count"][
        "rule"
    ]


def test_catalog_lineage_covers_seed_overlay_profile_forecast_and_bill_split():
    catalog = semantic_catalog()

    assert catalog["source_lineage"]["seed_ledger"]["basis"] == "synthetic"
    assert catalog["source_lineage"]["confirmed_reconciliation"]["table"] == (
        "ledger_reconciliation_entries"
    )
    assert catalog["source_lineage"]["bill_split"]["join_to"] == (
        "ledger_transactions.row_key"
    )

    edges = {
        (edge["from"], edge["to"], edge["relation"])
        for edge in catalog["edges"]
    }
    assert ("synthetic_dataset", "financial_profile", "pinned_to_snapshot") in edges
    assert ("ledger_fact_stream", "ledger_forecast", "aggregated_by") in edges
    assert ("bill_split", "ledger_transaction", "adjusts_personal_expense_for") in edges

    bill_edge = next(
        edge
        for edge in catalog["edges"]
        if edge["from"] == "bill_split" and edge["to"] == "ledger_transaction"
    )
    assert bill_edge["measure_effect"] == {
        "actual_expense": "subtract receivable_vnd once",
        "cash_outflow": "no change",
    }
    assert "Each leg of an internal transfer" in catalog["measures"]["count"]["rule"]
    assert "overlay row counts separately" in catalog["measures"]["count"]["rule"]
    assert "not an instruction" in catalog["edge_semantics"]["logical_flow"]
    forecast_node = next(node for node in catalog["nodes"] if node["id"] == "ledger_forecast")
    assert forecast_node["training_window"] == "three most recent complete calendar months"
    forecast_edge = next(
        edge
        for edge in catalog["edges"]
        if edge["from"] == "ledger_fact_stream" and edge["to"] == "ledger_forecast"
    )
    assert forecast_edge["predicted_net_rule"] == (
        "predicted_income_vnd - predicted_expense_vnd"
    )


def test_planner_operations_and_field_allowlists_are_explicit():
    planner = semantic_catalog()["capabilities"]["planner"]

    assert planner["read_only"] is True
    assert planner["identity_fields"] == []
    assert planner["operations"] == [
        "count",
        "list",
        "metric",
        "forecast",
        "top_counterparties",
    ]
    assert set(planner["fields"]) == {
        "operation",
        "start_date",
        "end_date",
        "category",
        "direction",
        "transaction_type",
        "group_by",
        "metric",
        "limit",
        "order_by",
    }
    assert planner["fields"]["category"]["values"] == sorted(_LEDGER_CATEGORIES)
    assert planner["fields"]["direction"]["values"] == ["expense", "income"]
    assert planner["fields"]["transaction_type"]["values"] == sorted(
        SUPPORTED_LEDGER_TRANSACTION_TYPES
    )

    operation_fields = planner["operation_fields"]
    assert operation_fields["count"]["filters"] == [
        "start_date",
        "end_date",
        "category",
        "direction",
        "transaction_type",
    ]
    assert operation_fields["count"]["optional"] == [
        "category",
        "direction",
        "transaction_type",
        "group_by",
    ]
    assert operation_fields["count"]["group_by"] == ["date", "category", "month"]
    assert operation_fields["count"]["required"] == [
        "operation",
        "start_date",
        "end_date",
    ]
    assert operation_fields["list"]["required"] == [
        "operation",
        "start_date",
        "end_date",
    ]
    assert operation_fields["metric"]["required"] == [
        "operation",
        "start_date",
        "end_date",
        "metric",
    ]
    assert operation_fields["list"]["filters"] == operation_fields["count"]["filters"]
    assert operation_fields["forecast"]["allowed_fields"] == ["operation"]
    assert operation_fields["forecast"]["optional"] == []
    assert planner["fields"]["limit"]["type"] == "integer"
    assert planner["fields"]["limit"]["minimum"] == 1
    assert planner["fields"]["limit"]["maximum"] == 20
    assert planner["aliases"]["category"]["ăn uống"] == "food"
    assert planner["aliases"]["direction"]["thu"] == "income"
    assert planner["aliases"]["direction"]["tiền ra"] == "expense"
    assert planner["aliases"]["transaction_type"]["hoàn tiền"] == "refund"
    assert planner["aliases"]["metric"]["dòng tiền ròng"] == "net_cashflow"


def test_metric_planner_constraints_match_registry_filters_and_groupings():
    planner = semantic_catalog()["capabilities"]["planner"]
    constraints = planner["metric_constraints"]

    assert planner["fields"]["metric"]["values"] == sorted(_METRICS)
    assert set(constraints) == set(_METRICS)
    assert constraints["actual_expense"]["filters"] == ["category"]
    assert constraints["actual_expense"]["filter_values"]["category"] == sorted(
        _LEDGER_CATEGORIES
    )
    assert constraints["actual_expense"]["group_by"] == ["date", "category", "month"]
    assert constraints["total_income"]["filters"] == []
    assert constraints["total_income"]["group_by"] == ["month"]
    assert constraints["net_cashflow"]["group_by"] == ["month"]
    assert all(item["metric_version"] == "v2" for item in constraints.values())
    assert "returns null" in semantic_catalog()["measures"]["savings_rate"]["rule"]

    for metric, constraint in constraints.items():
        assert constraint["filters"] == list(_METRICS[metric].filters)
        for group_by in constraint["group_by"]:
            _validate_request(
                metric=metric,
                filters={},
                period="2026-01-01:2026-01-31",
                compare=None,
                source="ledger",
                metric_version="v2",
                group_by=group_by,
            )

    try:
        _validate_request(
            metric="net_cashflow",
            filters={"category": "food"},
            period="2026-01-01:2026-01-31",
            compare=None,
            source="ledger",
            metric_version="v2",
            group_by=None,
        )
    except UnknownFilterError:
        pass
    else:  # pragma: no cover - regression guard with a more useful failure.
        raise AssertionError("registry unexpectedly accepted a category filter for net_cashflow")

    try:
        _validate_request(
            metric="cash_outflow",
            filters={},
            period="2026-01-01:2026-01-31",
            compare=None,
            source="ledger",
            metric_version="v2",
            group_by="category",
        )
    except InvalidGroupingError:
        pass
    else:  # pragma: no cover - regression guard with a more useful failure.
        raise AssertionError("registry unexpectedly accepted category grouping for cash_outflow")


def test_measure_rules_preserve_expense_and_outflow_distinction():
    measures = semantic_catalog()["measures"]

    assert "receivable_vnd" in measures["actual_expense"]["rule"]
    assert "refund" in measures["actual_expense"]["rule"]
    assert "Bill splits do not change this measure" in measures["cash_outflow"]["rule"]
    assert "internal_transfer" in measures["net_cashflow"]["rule"]
    assert "planner queries metric v2" in measures["savings_rate"]["rule"]
    assert "compatibility v1" in measures["savings_rate"]["rule"]


def test_planning_domain_uses_distinct_input_and_output_grains():
    planning = semantic_catalog()["domains"]["planning"]
    grains = planning["grains"]

    assert set(grains) == {
        "planning_snapshot",
        "actual_cashflow",
        "planned_cashflow",
        "forecast_month",
        "planning_scenario",
        "goal_allocation",
    }
    assert grains["planning_snapshot"]["table"] == "financial_snapshots"
    assert grains["actual_cashflow"]["source"] == "ledger_fact_stream"
    assert grains["planned_cashflow"]["table"] == "cashflow_items"
    assert "reserve_vnd is a balance floor" in grains["planned_cashflow"]["reserve_rule"]
    assert grains["forecast_month"]["horizon_rule"] == (
        "The target is the complete calendar month immediately following "
        "the last complete history month, not a caller-selected period."
    )
    assert grains["planning_scenario"]["table"] == "scenarios"
    assert grains["goal_allocation"]["key"] == ["scenario_id", "goal_id"]
    assert planning["entities"]["goal"]["table"] == "goals"
    assert planning["entities"]["planning_comparison"]["source"] == (
        "POST /agent/turns workflow response"
    )
    assert planning["entities"]["plan_draft"]["table"] == "drafts"

    workflow_outputs = planning["workflow_outputs"]
    assert workflow_outputs["queryable_by_deepseek"] is False
    assert workflow_outputs["statuses"]["queryable_by_deepseek"] is False
    assert workflow_outputs["scenario_status"]["queryable_by_deepseek"] is False
    assert planning["measures"]["reserve_shortfall_vnd"]["rule"] == (
        "max(reserve_vnd - minimum_balance_vnd, 0)"
    )
    assert planning["measures"]["original_goal_gap_vnd"]["status"].endswith(
        "not emitted separately"
    )
    assert planning["measures"]["remaining_gap_vnd"]["status"] == (
        "typed planning workflow output only"
    )
    assert planning["measures"]["remaining_gap_vnd"]["rule"] == (
        "target_vnd - funded_at_deadline_vnd after this scenario's allocation"
    )
    assert planning["measures"]["funded_at_deadline_vnd"]["status"] == (
        "typed planning workflow output only"
    )
    assert planning["measures"]["funded_at_deadline_vnd"]["rule"] == (
        "already_funded_vnd + new_allocation_vnd by the goal deadline"
    )
    assert planning["measures"]["scenario_delta"]["status"].endswith(
        "workflow comparison output only"
    )
    assert planning["measures"]["scenario_delta"]["rule"] == (
        "allocation_deltas[].delta_vnd is the signed difference in new_allocation_vnd "
        "for the changed-priority option minus the baseline option, for each goal; "
        "it compares allocation only"
    )
    assert "original_goal_gap_vnd" not in workflow_outputs["summary_measures"]
    assert "minimum_balance_date" in workflow_outputs["summary_measures"]
    assert planning["query_capabilities"]["planning_grains_queryable"] is False
    edges = {
        (edge["from"], edge["to"], edge["relation"])
        for edge in planning["edges"]
    }
    assert (
        "planning_snapshot",
        "planned_cashflow",
        "contains_scheduled_items",
    ) in edges
    assert ("planning_snapshot", "goal", "contains_existing_goals") in edges
    assert (
        "planning_snapshot",
        "planning_scenario",
        "bounds_scenario_to_snapshot",
    ) in edges
    assert ("actual_cashflow", "planning_scenario", "informs_latest_complete_month_check") in edges
    assert ("forecast_month", "planning_scenario", "informs_reserve_stress_gate") in edges
    assert (
        "planning_scenario",
        "goal_allocation",
        "produces_one_allocation_per_goal",
    ) in edges
    assert ("goal_allocation", "goal", "allocates_existing_goal") in edges
    assert (
        "planning_scenario",
        "planning_comparison",
        "paired_with_same_snapshot_and_horizon",
    ) in edges
    assert ("planning_scenario", "plan_draft", "may_be_selected_for_explicit_draft_creation") in edges


def test_bill_lifecycle_future_proposal_is_not_advertised_as_available():
    catalog = semantic_catalog()
    proposal = catalog["future_proposals"]["bill_lifecycle"]
    relations = {
        (item["from"], item["to"], item["relation"])
        for item in proposal["entities_and_relations"]
    }

    assert proposal["status"] == "proposal_only_not_implemented"
    assert proposal["included_in_semantic_planner"] is False
    assert ("bill", "bill_item", "has_items") in relations
    assert ("bill_item", "bill_item_share", "allocated_to") in relations
    assert ("bill_item_share", "payment_request", "aggregates_into") in relations
    assert ("payment_request", "recipient", "payable_by") in relations
    assert ("bill", "ledger_transaction", "optionally_links_source_transaction") in relations
    assert proposal["current_bill_split"]["status"] == "implemented"
    assert proposal["current_bill_split"]["source_transaction_required"] is True
    assert proposal["current_bill_split"]["source_key"] == "source_row_key"
    assert proposal["payment_request_grain"] == (
        "One proposed request per bill and recipient, aggregating that recipient's "
        "shares across the bill's items."
    )


def test_planner_projection_contains_query_vocabulary_only():
    planner = semantic_planner_catalog()

    assert planner["operations"] == [
        "count",
        "list",
        "metric",
        "forecast",
        "top_counterparties",
    ]
    assert "transaction_type" in planner["fields"]
    assert "workflow_outputs" not in planner
    assert "future_proposals" not in planner
    assert "nodes" not in planner
    assert "domains" not in planner
    assert planner["identity_fields"] == []


def test_counterparty_is_a_dimension_and_only_the_ranking_operation_reaches_it():
    catalog = semantic_catalog()
    dimension = catalog["dimensions"]["counterparty"]
    planner = catalog["capabilities"]["planner"]

    assert dimension["physical_column"] is False
    assert "group_by" not in planner["operation_fields"]["top_counterparties"]["allowed_fields"]
    assert planner["operation_fields"]["top_counterparties"]["allowed_fields"] == [
        "operation",
        "start_date",
        "end_date",
        "direction",
        "category",
        "limit",
    ]
    assert "counterparty" not in planner["fields"]["group_by"]["values"]
    assert planner["fields"]["order_by"]["values"] == ["date_desc", "amount_desc"]
    assert "order_by" in planner["operation_fields"]["list"]["allowed_fields"]
    assert "order_by" not in planner["operation_fields"]["count"]["allowed_fields"]
