"""Read-only semantic catalog for the ledger and planning workflow.

This module describes the graph for typed server-side tools. It does not
connect to a database, execute a query, or accept a session/user identifier.
Metric names, category filters, and metric groupings are taken from the
existing semantic registry so the planner vocabulary follows the same
allowlists as ``query_metric``.
"""

from __future__ import annotations

from typing import Any

from ..db_schema import SUPPORTED_LEDGER_TRANSACTION_TYPES
from . import registry as _registry
from .definitions import structured_catalog

_PLANNER_OPERATIONS = ("count", "list", "metric", "forecast", "top_counterparties")
_COUNT_GROUPINGS = ("date", "category", "month")
_METRIC_GROUPING_CANDIDATES = ("date", "category", "month")
_PROBE_PERIOD = "2026-01-01:2026-01-31"


def _metric_supports_grouping(metric: str, group_by: str) -> bool:
    """Ask the registry's own validator whether this metric can be grouped."""
    try:
        _registry._validate_request(
            metric=metric,
            filters={},
            period=_PROBE_PERIOD,
            compare=None,
            source="ledger",
            metric_version="v2",
            group_by=group_by,
        )
    except _registry.SemanticLayerError:
        return False
    return True


def _metric_constraints() -> dict[str, dict[str, Any]]:
    """Return JSON-safe constraints derived from the live metric registry."""
    constraints: dict[str, dict[str, Any]] = {}
    for name, definition in sorted(_registry._METRICS.items()):
        filter_values: dict[str, list[str]] = {}
        if "category" in definition.filters:
            filter_values["category"] = sorted(_registry._LEDGER_CATEGORIES)
        constraints[name] = {
            "unit": definition.unit,
            "source": "ledger",
            "metric_version": "v2",
            "description": definition.description,
            "filters": list(definition.filters),
            "filter_values": filter_values,
            "group_by": [
                group_by
                for group_by in _METRIC_GROUPING_CANDIDATES
                if _metric_supports_grouping(name, group_by)
            ],
        }
    return constraints


def semantic_catalog() -> dict[str, Any]:
    """Build the JSON-serializable catalog of ledger and planning semantics.

    The returned object is freshly allocated on each call, so a consumer can
    safely add local annotations without mutating module-level catalog state.
    Dates are Asia/Ho_Chi_Minh calendar dates; monetary values are integer VND.
    """
    categories = sorted(_registry._LEDGER_CATEGORIES)
    metrics = sorted(_registry._METRICS)
    metric_constraints = _metric_constraints()
    metric_groupings = sorted(
        {
            group_by
            for constraint in metric_constraints.values()
            for group_by in constraint["group_by"]
        }
    )

    catalog = {
        "catalog_version": "2",
        "grain": {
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
        },
        "dimensions": {
            "date": {
                "field": "transaction_date",
                "type": "date",
                "timezone": "Asia/Ho_Chi_Minh",
                "range": "inclusive calendar dates",
            },
            "category": {
                "field": "category",
                "type": "enum",
                "values": categories,
            },
            "direction": {
                "field": "direction",
                "type": "enum",
                "values": ["expense", "income"],
                "description": "Cash movement direction; amount_vnd remains positive.",
            },
            "transaction_type": {
                "field": "canonical_transaction_type",
                "type": "enum",
                "physical_column": False,
                "values": sorted(SUPPORTED_LEDGER_TRANSACTION_TYPES),
                "description": (
                    "Canonical business type from semantic sidecars, with a legacy "
                    "direction/category inference when no sidecar row exists."
                ),
            },
            "month": {
                "field": "transaction_date",
                "type": "derived_calendar_month",
                "key_format": "YYYY-MM",
            },
            "counterparty": {
                "field": "ledger_counterparties.alias",
                "type": "pseudonymous_alias",
                "physical_column": False,
                "values": "fictional aliases (landlord, employer, merchant, family member...)",
                "kinds": [
                    "person",
                    "merchant",
                    "utility",
                    "bank",
                    "employer",
                    "client",
                    "institution",
                ],
                "description": (
                    "Who received (expense) or paid (income) a seed-ledger movement, attached "
                    "through a sidecar so the ledger grain is unchanged. Internal transfers and "
                    "refunds have none. Queryable only through operation='top_counterparties'."
                ),
            },
        },
        "source_lineage": {
            "seed_ledger": {
                "fact_table": "ledger_transactions",
                "manifest_table": "demo_datasets",
                "scope_keys": ["session_id", "dataset_id"],
                "basis": "synthetic",
                "version_field": "demo_datasets.seed_version",
                "date_bounds": ["demo_datasets.history_start", "demo_datasets.history_end"],
                "query_cutoff": (
                    "transaction_date must be before manifest as_of_date and no later than "
                    "the pinned current snapshot as_of_date"
                ),
            },
            "confirmed_reconciliation": {
                "table": "ledger_reconciliation_entries",
                "scope_keys": ["session_id", "dataset_id"],
                "inclusion": "confirmed entries only; appended to the session ledger fact set",
                "type_derivation": "infer from direction and category",
            },
            "canonical_transaction_type": {
                "sidecar_tables": [
                    "ledger_transaction_semantics",
                    "ledger_extended_transaction_semantics",
                ],
                "legacy_fallback": "infer_legacy_transaction_type(direction, category)",
            },
            "bill_split": {
                "table": "ledger_bill_splits",
                "scope_keys": ["session_id", "dataset_id", "source_row_key"],
                "join_to": "ledger_transactions.row_key",
                "effect": (
                    "A committed split contributes receivable_vnd to the source expense's "
                    "personal-expense adjustment; the source cash movement is unchanged."
                ),
            },
        },
        "measures": {
            "count": {
                "unit": "rows",
                "rule": (
                    "Count each movement row in the session ledger fact set. Each leg of an "
                    "internal transfer counts as its own row; each confirmed reconciliation "
                    "overlay row counts separately, without deduplication against seed rows. "
                    "Bill-split sidecars do not add movement rows."
                ),
            },
            "total_income": {
                "unit": "VND",
                "rule": (
                    "Sum salary_income, freelance_income, and allowance_income; exclude "
                    "refunds, receivable collections, and other transaction types."
                ),
            },
            "net_cashflow": {
                "unit": "VND",
                "rule": (
                    "Sum income-direction amounts minus expense-direction amounts, excluding "
                    "internal_transfer legs. Includes refunds, debt principal, paid-on-behalf, "
                    "and receivable collections as cash movements."
                ),
            },
            "actual_expense": {
                "unit": "VND",
                "rule": (
                    "Personal consumption expense: expense rows contribute amount_vnd minus "
                    "committed bill receivable_vnd; refund rows subtract amount_vnd. Other "
                    "transaction types contribute zero. Results are not floored at zero."
                ),
            },
            "cash_outflow": {
                "unit": "VND",
                "rule": (
                    "Gross external outflow: sum expense-direction rows except internal "
                    "transfers. Includes debt principal and paid-on-behalf; incoming refunds "
                    "do not reduce outflow. Bill splits do not change this measure."
                ),
            },
            "savings_rate": {
                "unit": "ratio",
                "rule": (
                    "The planner queries metric v2: (recognized income - personal "
                    "actual_expense) / recognized income; it can be negative and returns "
                    "null when recognized income is zero. The registry's compatibility v1 "
                    "clamps to [0, 1] and returns 0 when income is zero."
                ),
                "planner_metric_version": "v2",
            },
        },
        "nodes": [
            {"id": "ledger_transaction", "kind": "fact", "table": "ledger_transactions"},
            {"id": "ledger_fact_stream", "kind": "logical_fact_set"},
            {"id": "synthetic_dataset", "kind": "manifest", "table": "demo_datasets"},
            {
                "id": "confirmed_reconciliation",
                "kind": "confirmed_overlay",
                "table": "ledger_reconciliation_entries",
            },
            {
                "id": "canonical_transaction_type",
                "kind": "derived_dimension",
                "tables": [
                    "ledger_transaction_semantics",
                    "ledger_extended_transaction_semantics",
                ],
            },
            {
                "id": "financial_profile",
                "kind": "snapshot",
                "tables": ["financial_snapshots", "cashflow_items", "goals"],
            },
            {
                "id": "ledger_forecast",
                "kind": "forecast",
                "implementation": "forecast_ledger",
                "model_version": "rolling_median_3m_v2",
                "basis": "synthetic",
                "training_window": "three most recent complete calendar months",
                "horizon": "next complete calendar month",
            },
            {"id": "bill_split", "kind": "sidecar", "table": "ledger_bill_splits"},
            {
                "id": "counterparty",
                "kind": "sidecar_dimension",
                "tables": ["ledger_counterparties", "ledger_transaction_counterparties"],
            },
        ],
        "edge_semantics": {
            "physical_join": "join_keys name executable table join columns.",
            "logical_flow": (
                "Describes lineage or aggregation behavior only; it is not an instruction "
                "to generate a SQL join."
            ),
        },
        "edges": [
            {
                "from": "ledger_transaction",
                "to": "synthetic_dataset",
                "edge_type": "physical_join",
                "relation": "belongs_to",
                "join_keys": [
                    "ledger_transactions.session_id=demo_datasets.session_id",
                    "ledger_transactions.dataset_id=demo_datasets.id",
                ],
            },
            {
                "from": "synthetic_dataset",
                "to": "financial_profile",
                "edge_type": "physical_join",
                "relation": "pinned_to_snapshot",
                "join_keys": [
                    "demo_datasets.session_id=financial_snapshots.session_id",
                    "demo_datasets.snapshot_id=financial_snapshots.id",
                ],
            },
            {
                "from": "ledger_transaction",
                "to": "ledger_fact_stream",
                "edge_type": "logical_flow",
                "relation": "included_as_seed_fact",
            },
            {
                "from": "confirmed_reconciliation",
                "to": "ledger_fact_stream",
                "edge_type": "logical_flow",
                "relation": "appended_as_confirmed_overlay",
                "scope_keys": ["session_id", "dataset_id"],
            },
            {
                "from": "canonical_transaction_type",
                "to": "ledger_fact_stream",
                "edge_type": "physical_join",
                "relation": "classifies_transaction",
                "join_keys": [
                    "ledger_transaction_semantics.transaction_id=ledger_transactions.id",
                    "ledger_extended_transaction_semantics.transaction_id=ledger_transactions.id",
                ],
            },
            {
                "from": "ledger_fact_stream",
                "to": "ledger_forecast",
                "edge_type": "logical_flow",
                "relation": "aggregated_by",
                "measures": ["total_income", "actual_expense", "cash_outflow"],
                "outputs": [
                    "predicted_income_vnd",
                    "predicted_expense_vnd",
                    "predicted_cash_outflow_vnd",
                    "predicted_net_vnd",
                ],
                "predicted_net_rule": "predicted_income_vnd - predicted_expense_vnd",
            },
            {
                "from": "counterparty",
                "to": "ledger_transaction",
                "edge_type": "physical_join",
                "relation": "received_or_paid",
                "join_keys": [
                    "ledger_transaction_counterparties.transaction_id=ledger_transactions.id",
                    "ledger_transaction_counterparties.counterparty_id=ledger_counterparties.id",
                ],
            },
            {
                "from": "bill_split",
                "to": "ledger_transaction",
                "edge_type": "physical_join",
                "relation": "adjusts_personal_expense_for",
                "join_keys": [
                    "ledger_bill_splits.session_id=ledger_transactions.session_id",
                    "ledger_bill_splits.dataset_id=ledger_transactions.dataset_id",
                    "ledger_bill_splits.source_row_key=ledger_transactions.row_key",
                ],
                "measure_effect": {
                    "actual_expense": "subtract receivable_vnd once",
                    "cash_outflow": "no change",
                },
            },
        ],
        "capabilities": {
            "planner": {
                "description": (
                    "Allowlisted read-only vocabulary for authenticated server tools; "
                    "it is not free-form SQL and does not accept identity fields."
                ),
                "read_only": True,
                "identity_fields": [],
                "operations": list(_PLANNER_OPERATIONS),
                "fields": {
                    "operation": {"type": "enum", "values": list(_PLANNER_OPERATIONS)},
                    "start_date": {
                        "type": "date",
                        "format": "YYYY-MM-DD",
                        "timezone": "Asia/Ho_Chi_Minh",
                        "inclusive": True,
                    },
                    "end_date": {
                        "type": "date",
                        "format": "YYYY-MM-DD",
                        "timezone": "Asia/Ho_Chi_Minh",
                        "inclusive": True,
                    },
                    "category": {"type": "enum", "values": categories},
                    "direction": {"type": "enum", "values": ["expense", "income"]},
                    "transaction_type": {
                        "type": "enum",
                        "values": sorted(SUPPORTED_LEDGER_TRANSACTION_TYPES),
                    },
                    "group_by": {
                        "type": "enum",
                        "values": sorted(set(_COUNT_GROUPINGS) | set(metric_groupings)),
                    },
                    "metric": {"type": "enum", "values": metrics},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                    "order_by": {
                        "type": "enum",
                        "values": ["date_desc", "amount_desc"],
                        "description": "list only; date_desc is newest first, amount_desc is largest first.",
                    },
                },
                "operation_fields": {
                    "count": {
                        "required": ["operation", "start_date", "end_date"],
                        "optional": ["category", "direction", "transaction_type", "group_by"],
                        "allowed_fields": [
                            "operation",
                            "start_date",
                            "end_date",
                            "category",
                            "direction",
                            "transaction_type",
                            "group_by",
                        ],
                        "filters": [
                            "start_date",
                            "end_date",
                            "category",
                            "direction",
                            "transaction_type",
                        ],
                        "group_by": list(_COUNT_GROUPINGS),
                    },
                    "list": {
                        "required": ["operation", "start_date", "end_date"],
                        "optional": [
                            "category",
                            "direction",
                            "transaction_type",
                            "limit",
                            "order_by",
                        ],
                        "allowed_fields": [
                            "operation",
                            "start_date",
                            "end_date",
                            "category",
                            "direction",
                            "transaction_type",
                            "limit",
                            "order_by",
                        ],
                        "filters": [
                            "start_date",
                            "end_date",
                            "category",
                            "direction",
                            "transaction_type",
                        ],
                    },
                    "metric": {
                        "required": ["operation", "start_date", "end_date", "metric"],
                        "optional": ["category", "group_by"],
                        "allowed_fields": [
                            "operation",
                            "metric",
                            "start_date",
                            "end_date",
                            "category",
                            "group_by",
                        ],
                        "constraints_from": "metric_constraints",
                    },
                    "forecast": {
                        "required": ["operation"],
                        "optional": [],
                        "allowed_fields": ["operation"],
                    },
                    "top_counterparties": {
                        "required": ["operation", "start_date", "end_date"],
                        "optional": ["direction", "category", "limit"],
                        "allowed_fields": [
                            "operation",
                            "start_date",
                            "end_date",
                            "direction",
                            "category",
                            "limit",
                        ],
                        "filters": ["start_date", "end_date", "direction", "category"],
                        "description": (
                            "Rank counterparties by gross amount in the period. direction "
                            "'expense' (default) is who money went to; 'income' is who paid "
                            "the user. Use it for 'who did I pay/transfer the most to'."
                        ),
                    },
                },
                "metric_constraints": metric_constraints,
                "aliases": {
                    "operation": {
                        "đếm": "count",
                        "liệt kê": "list",
                        "tính chỉ số": "metric",
                        "dự báo": "forecast",
                        "chuyển/trả nhiều nhất cho ai": "top_counterparties",
                        "xếp hạng người nhận": "top_counterparties",
                    },
                    "category": {
                        "lương": "salary",
                        "làm thêm": "freelance",
                        "phụ cấp": "allowance",
                        "trợ cấp": "allowance",
                        "tiền nhà": "housing",
                        "nhà ở": "housing",
                        "ăn uống": "food",
                        "điện nước": "utilities",
                        "đi lại": "transport",
                        "hỗ trợ gia đình": "family_support",
                        "học phí": "education",
                        "sinh hoạt cá nhân": "lifestyle",
                        "y tế": "medical",
                        "mua sắm": "shopping",
                    },
                    "direction": {
                        "thu": "income",
                        "chi": "expense",
                        "giao dịch chi": "expense",
                        "tiền ra": "expense",
                    },
                    "transaction_type": {
                        "lương": "salary_income",
                        "thu nhập lương": "salary_income",
                        "thu nhập tự do": "freelance_income",
                        "thu nhập làm thêm": "freelance_income",
                        "phụ cấp": "allowance_income",
                        "trợ cấp": "allowance_income",
                        "chi tiêu": "expense",
                        "chuyển khoản nội bộ": "internal_transfer",
                        "hoàn tiền": "refund",
                        "trả gốc nợ": "debt_principal_repayment",
                        "chi hộ": "paid_on_behalf",
                        "trả hộ": "paid_on_behalf",
                        "thu hồi khoản phải thu": "receivable",
                    },
                    "metric": {
                        "thu nhập": "total_income",
                        "dòng tiền ròng": "net_cashflow",
                        "chi tiêu thực tế": "actual_expense",
                        "tiền ra": "cash_outflow",
                        "tỷ lệ tiết kiệm": "savings_rate",
                    },
                },
            }
        },
    }

    # The stable legacy top-level ledger keys remain available. The explicit
    # domains below clarify the separate grain of each planning data product.
    planner = catalog["capabilities"]["planner"]
    planner["description"] = (
        "Only these read-only ledger operations are available to the semantic planner. "
        "Planning outputs and proposed future bill entities are not query capabilities."
    )
    planner["aliases"]["transaction_type"] = dict(
        sorted(planner["aliases"]["transaction_type"].items())
    )
    # AC6: the structured-query vocabulary is generated from definitions.py, the same objects the
    # semantic compiler computes from, so this description cannot drift from the arithmetic.
    catalog["structured_query"] = structured_catalog()
    catalog["domains"] = {
        "ledger": {
            "description": (
                "Session-scoped cash-movement history from synthetic seed rows and "
                "confirmed reconciliation overlays."
            ),
            "grain": catalog["grain"],
            "dimensions": catalog["dimensions"],
            "measures": catalog["measures"],
            "source_lineage": catalog["source_lineage"],
        },
        "planning": {
            "description": (
                "Snapshot-based workflow calculations. These semantic grains explain "
                "typed workflow inputs and outputs; they are not model query targets."
            ),
            "grains": {
                "planning_snapshot": {
                    "entity": "planning_snapshot",
                    "table": "financial_snapshots",
                    "key": ["session_id", "id"],
                    "version_key": ["session_id", "version"],
                    "description": (
                        "One immutable balance, reserve, and as-of date snapshot for a "
                        "session version."
                    ),
                    "date_field": "as_of_date",
                    "measures": ["balance_vnd", "reserve_vnd"],
                },
                "actual_cashflow": {
                    "entity": "actual_cashflow_month",
                    "source": "ledger_fact_stream",
                    "key": ["session_id", "snapshot_id", "calendar_month"],
                    "description": (
                        "A calendar-month aggregate of actual ledger movements, scoped to "
                        "the current authenticated session and pinned snapshot."
                    ),
                    "measures": ["total_income", "actual_expense", "cash_outflow", "net_cashflow"],
                    "date_dimension": "Asia/Ho_Chi_Minh calendar month",
                },
                "planned_cashflow": {
                    "entity": "planned_cashflow_occurrence",
                    "table": "cashflow_items",
                    "key": ["snapshot_id", "item_id", "due_date"],
                    "description": (
                        "One scheduled income or expense occurrence from the profile snapshot; "
                        "monthly recurrence is expanded into dated occurrences."
                    ),
                    "amount": {
                        "field": "amount_vnd",
                        "unit": "VND",
                        "integer": True,
                        "stored_positive": True,
                        "sign_source": "kind",
                    },
                    "reserve_rule": "reserve_vnd is a balance floor, not a planned expense",
                },
                "forecast_month": {
                    "entity": "ledger_forecast_month",
                    "source": "forecast_ledger artifact",
                    "key": ["snapshot_id", "forecast_month"],
                    "description": (
                        "One synthetic monthly ledger forecast from the rolling median of "
                        "the three most recent complete calendar months."
                    ),
                    "horizon_rule": (
                        "The target is the complete calendar month immediately following "
                        "the last complete history month, not a caller-selected period."
                    ),
                    "measures": [
                        "predicted_income_vnd",
                        "predicted_expense_vnd",
                        "predicted_cash_outflow_vnd",
                        "predicted_net_vnd",
                    ],
                    "basis": "synthetic",
                },
                "planning_scenario": {
                    "entity": "planning_scenario",
                    "table": "scenarios",
                    "key": ["session_id", "id"],
                    "description": (
                        "One server-calculated purchase or optimization result tied to one "
                        "session snapshot. Optimization options share the same horizon and "
                        "forecast stress assumptions."
                    ),
                    "measures": [
                        "feasible",
                        "minimum_balance_vnd",
                        "reserve_shortfall_vnd",
                    ],
                    "not_a_query_capability": True,
                },
                "goal_allocation": {
                    "entity": "goal_allocation",
                    "source": "scenarios.result_json.allocation",
                    "key": ["scenario_id", "goal_id"],
                    "description": (
                        "One integer-VND allocation for one existing goal within one "
                        "optimization scenario."
                    ),
                    "measures": [
                        "new_allocation_vnd",
                        "remaining_gap_vnd",
                        "funded_at_deadline_vnd",
                    ],
                    "not_a_query_capability": True,
                },
            },
            "entities": {
                "goal": {
                    "table": "goals",
                    "key": ["snapshot_id", "id"],
                    "description": "One pre-existing user goal attached to a snapshot.",
                },
                "planning_comparison": {
                    "source": "POST /agent/turns workflow response",
                    "grain": "one pair of server-calculated options per selected goal, snapshot, and horizon",
                    "description": (
                        "A typed workflow response that carries the current baseline and "
                        "changed-priority options; it is not a persisted queryable fact."
                    ),
                },
                "plan_draft": {
                    "table": "drafts",
                    "key": ["session_id", "id"],
                    "description": (
                        "One pending plan draft derived from a selected current scenario; "
                        "commit still requires explicit UI confirmation."
                    ),
                },
            },
            "measures": {
                "original_goal_gap_vnd": {
                    "unit": "VND",
                    "rule": "target_vnd - funded_vnd for an existing snapshot goal",
                    "status": "derivable from snapshot goal fields; not emitted separately",
                },
                "new_allocation_vnd": {
                    "unit": "VND",
                    "rule": (
                        "integer-VND amount newly assigned to one goal by an optimization "
                        "scenario"
                    ),
                    "status": "typed planning workflow output only",
                },
                "remaining_gap_vnd": {
                    "unit": "VND",
                    "rule": "target_vnd - funded_at_deadline_vnd after this scenario's allocation",
                    "status": "typed planning workflow output only",
                },
                "funded_at_deadline_vnd": {
                    "unit": "VND",
                    "rule": "already_funded_vnd + new_allocation_vnd by the goal deadline",
                    "status": "typed planning workflow output only",
                },
                "minimum_balance_vnd": {
                    "unit": "VND",
                    "rule": "lowest projected balance over the evaluated workflow horizon",
                    "status": "typed planning workflow output only",
                },
                "minimum_balance_date": {
                    "unit": "Asia/Ho_Chi_Minh calendar date",
                    "rule": (
                        "earliest projected cashflow checkpoint at which the minimum "
                        "balance occurs"
                    ),
                    "status": "workflow-derived output only; not a planner query field",
                },
                "reserve_shortfall_vnd": {
                    "unit": "VND",
                    "rule": "max(reserve_vnd - minimum_balance_vnd, 0)",
                    "status": "typed planning workflow output only",
                },
                "scenario_delta": {
                    "unit": "VND",
                    "rule": (
                        "allocation_deltas[].delta_vnd is the signed difference in "
                        "new_allocation_vnd for the changed-priority option minus the "
                        "baseline option, for each goal; it compares allocation only"
                    ),
                    "status": "typed planning workflow comparison output only",
                },
            },
            "workflow_outputs": {
                "statuses": {
                    "source": "agent_workflows.status",
                    "values": [
                        "collecting",
                        "comparison_ready",
                        "awaiting_confirmation",
                        "completed",
                    ],
                    "queryable_by_deepseek": False,
                },
                "scenario_status": {
                    "fields": ["feasible", "reason", "unmet_goals"],
                    "source": "server-calculated scenario result",
                    "queryable_by_deepseek": False,
                },
                "summary_measures": [
                    "new_allocation_vnd",
                    "remaining_gap_vnd",
                    "funded_at_deadline_vnd",
                    "minimum_balance_vnd",
                    "minimum_balance_date",
                    "reserve_shortfall_vnd",
                    "scenario_delta",
                ],
                "queryable_by_deepseek": False,
            },
            "query_capabilities": {
                "semantic_planner_operations": list(_PLANNER_OPERATIONS),
                "planning_grains_queryable": False,
            },
            "edge_semantics": {
                "physical_join": "join_keys identify declared database foreign-key paths.",
                "logical_flow": (
                    "A workflow data dependency only; it is not an instruction to query "
                    "or join SQL tables."
                ),
            },
            "edges": [
                {
                    "from": "planning_snapshot",
                    "to": "planned_cashflow",
                    "edge_type": "physical_join",
                    "relation": "contains_scheduled_items",
                    "join_keys": ["cashflow_items.snapshot_id=financial_snapshots.id"],
                },
                {
                    "from": "planning_snapshot",
                    "to": "goal",
                    "edge_type": "physical_join",
                    "relation": "contains_existing_goals",
                    "join_keys": ["goals.snapshot_id=financial_snapshots.id"],
                },
                {
                    "from": "planning_snapshot",
                    "to": "planning_scenario",
                    "edge_type": "physical_join",
                    "relation": "bounds_scenario_to_snapshot",
                    "join_keys": [
                        "scenarios.session_id=financial_snapshots.session_id",
                        "scenarios.snapshot_id=financial_snapshots.id",
                    ],
                },
                {
                    "from": "actual_cashflow",
                    "to": "planning_scenario",
                    "edge_type": "logical_flow",
                    "relation": "informs_latest_complete_month_check",
                },
                {
                    "from": "forecast_month",
                    "to": "planning_scenario",
                    "edge_type": "logical_flow",
                    "relation": "informs_reserve_stress_gate",
                },
                {
                    "from": "planning_scenario",
                    "to": "goal_allocation",
                    "edge_type": "logical_flow",
                    "relation": "produces_one_allocation_per_goal",
                },
                {
                    "from": "goal_allocation",
                    "to": "goal",
                    "edge_type": "logical_flow",
                    "relation": "allocates_existing_goal",
                    "key": "goal_id",
                },
                {
                    "from": "planning_scenario",
                    "to": "planning_comparison",
                    "edge_type": "logical_flow",
                    "relation": "paired_with_same_snapshot_and_horizon",
                },
                {
                    "from": "planning_scenario",
                    "to": "plan_draft",
                    "edge_type": "logical_flow",
                    "relation": "may_be_selected_for_explicit_draft_creation",
                },
            ],
        },
    }
    catalog["future_proposals"] = {
        "bill_lifecycle": {
            "status": "proposal_only_not_implemented",
            "included_in_semantic_planner": False,
            "entities_and_relations": [
                {"from": "bill", "to": "bill_item", "relation": "has_items"},
                {"from": "bill_item", "to": "bill_item_share", "relation": "allocated_to"},
                {
                    "from": "bill_item_share",
                    "to": "payment_request",
                    "relation": "aggregates_into",
                },
                {"from": "payment_request", "to": "recipient", "relation": "payable_by"},
                {
                    "from": "bill",
                    "to": "ledger_transaction",
                    "relation": "optionally_links_source_transaction",
                },
            ],
            "current_bill_split": {
                "status": "implemented",
                "table": "ledger_bill_splits",
                "source_transaction_required": True,
                "source_key": "source_row_key",
                "description": (
                    "The current bill-split flow requires linking an existing ledger expense; "
                    "it does not create a standalone bill with no source transaction."
                ),
            },
            "payment_request_grain": (
                "One proposed request per bill and recipient, aggregating that recipient's "
                "shares across the bill's items."
            ),
        }
    }
    return catalog


def semantic_planner_catalog() -> dict[str, Any]:
    """Return only the allowlisted vocabulary that may enter the planner prompt.

    Workflow outputs and future proposals are intentionally omitted. This is
    the direct planner-spec object expected by semantic plan validation.
    """
    return semantic_catalog()["capabilities"]["planner"]
