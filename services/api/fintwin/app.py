"""API spine wired to the PostgreSQL release schema via repository.py/db_schema.py/seed.py (B04).

Every write still follows draft -> explicit UI confirmation -> idempotent DB
transaction -> receipt (AGENTS.md). The old direct-write `PATCH /profile`
route is gone; profile edits go through `POST /profile/drafts` +
`POST /profile/drafts/{id}/confirm`, exactly like plan drafts.

Storage: this module talks to the SQLAlchemy Core tables in `db_schema.py`
through a single `Engine`. In production/integration that engine points at
PostgreSQL via `FINTWIN_POSTGRES_URL` (or `FINTWIN_DATABASE_URL`). For local,
zero-config dev and for this module's own fast tests, no Postgres is
required: the same table definitions also work against a SQLite file
(`FINTWIN_DB_PATH`, default `./fintwin.db`), which is how `tests/test_api.py`
proves routing/validation/ownership behavior without Docker. SQLite is never
treated as proof of PostgreSQL locking/transaction semantics -- that proof is
`tests/test_db.py` and `tests/test_postgres_schema.py` against a real
PostgreSQL container (see `compose.pgtest.yaml`).

Known migration note: a `fintwin.db` file created by the *old* raw-sqlite3
schema (pre-B04) is not compatible with the SQLAlchemy tables below (same
table names, different columns). Point `FINTWIN_DB_PATH` at a fresh file
rather than hand-editing or deleting the old one from the shell (protected
by `scripts/harness/block-protected-writes.sh`; see AGENTS.md).
"""

import hashlib
import os
import re
import time
import uuid
from _thread import LockType
from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Lock
from typing import Annotated, Any, Literal, NoReturn
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import Engine, and_, create_engine, func, select
from sqlalchemy.engine import Connection, Row
from starlette.concurrency import run_in_threadpool

from . import bill_vision
from .advice import GoalAdviceInput, goal_funding_brief
from .agent.advice_answers import goal_advice_text
from .agent.amount_support import supported_purchase_amount
from .agent.cashflow_answers import cashflow_facts, cashflow_reply
from .agent.composer import compose
from .agent.conversation_frame import (
    FrameStore,
    PurchaseFrame,
    SlotSource,
    apply_purchase_defaults,
    assumptions_text,
    frame_from_intent,
    mentions_date,
    merge_followup_with_sources,
    next_purchase_question,
)
from .agent.core import ContextInfo, CoreOutcome, run_agent_core
from .agent.facts import Fact, FactSet, render
from .agent.image_context import image_facts, image_fallback
from .agent.input_guard import InputRejected
from .agent.input_guard import clean as clean_agent_input
from .agent.insights import (
    CATEGORY_LABELS,
    METRIC_LABELS,
    PAYMENT_LABELS,
    CompareInputs,
    GoalAdviceArguments,
    asks_transaction_count,
    can_plan_transaction_count,
    compare_inputs_text,
    compare_missing_text,
    compare_request_data,
    compare_result_text,
    counterparty_answer_text,
    metric_answer_text,
    month_bounds,
    parse_insight_intent,
    parse_transaction_count,
    period_label,
    previous_period,
    resolve_compare_inputs,
    shift_month,
    ui_only_text,
)
from .agent.llm_client import JsonChatClient, client_from_env
from .agent.llm_nlu import (
    Interpretation,
    LlmIntentInterpreter,
    PlanningHints,
    merge_with_rules,
    rule_is_confident,
    without_unsupported_rule_amount,
)
from .agent.option_reference import (
    OptionMemory,
    OptionRequest,
    ShownOptions,
    option_number,
    parse_option_request,
)
from .agent.period_hints import money_period_question, named_year
from .agent.planning import PlanningCommand, fold_text, is_planning_start, parse_planning_command
from .agent.profile_answers import profile_funds_text, profile_overview_text
from .agent.profile_overview_answers import profile_facts, profile_overview_reply
from .agent.read_loop import LoopOutcome, ToolFact, ToolNoData, run_read_loop
from .agent.read_tools import (
    ForecastProvenance,
    InvalidReadToolArguments,
    LedgerPeriodNotCovered,
    MonthlyForecastReadResult,
    ProfileCompletenessReadResult,
    ProfilePreferencesReadResult,
    ProfileReadResult,
    ReadToolRegistry,
    StaleReadSnapshot,
    assess_task_completeness,
    bind_authenticated_read_context,
)
from .agent.semantic_planner import (
    SemanticPlannerUnavailable,
    plan_semantic_question,
    semantic_planner_configured,
)
from .agent.social import is_social_turn, social_fallback, social_reply
from .agent.text_router import (
    CounterpartyArguments,
    MetricArguments,
    PurchaseArguments,
    TextIntent,
    _amounts,
    _fold,
    missing_purchase_fields,
    parse_text_intent,
)
from .agent.tools.base import ToolContext
from .agent.topic import TopicStore, topic_line
from .agent.turn_replay import TurnReplay
from .agent.vi_format import format_date, format_vnd
from .agent.workflows import (
    ActiveWorkflowExists,
    StaleWorkflowRevision,
    WorkflowRecord,
    advance_agent_workflow,
    complete_agent_workflow_for_draft,
    get_agent_workflow,
    open_agent_workflow,
    update_agent_workflow_state,
)
from .bill_splitting import BillSplitValidationError, build_bill_split_preview
from .cashflow import cashflow_stability
from .db_schema import (
    bill_split_drafts,
    canonical_transaction_type_expression,
    cashflow_items,
    conversation_messages,
    conversations,
    demo_datasets,
    drafts,
    financial_snapshots,
    goals,
    ledger_accounts,
    ledger_bill_splits,
    ledger_extended_transaction_semantics,
    ledger_receivable_collections,
    ledger_receivables,
    ledger_refund_links,
    ledger_transaction_accounts,
    ledger_transaction_semantics,
    ledger_transactions,
    ledger_transfer_pairs,
    metadata,
    plans,
    profile_context_drafts,
    sessions,
)
from .events import UiEvent, accept_event
from .finance import (
    CashItem,
    Snapshot,
    _add_months,
    next_cash_item_date,
    safe_to_spend,
    simulate_purchase,
)
from .forecast_risk import (
    ForecastMonthIneligibleError,
    ForecastRiskError,
    MonthlyForecast,
    compare_monthly_forecast_risk,
    forecast_stress_snapshot,
)
from .forecasting import forecast_cashflow
from .ledger_forecast import (
    InsufficientLedgerHistoryError,
    LedgerDatasetNotFoundError,
    LedgerForecastError,
    forecast_ledger,
)
from .ledger_routes import create_ledger_router
from .optimizer import GoalSpec, optimize_goals
from .personalization import compute_priority_preference, fetch_draft_history
from .profile_context import build_profile_context, monthly_flow_series
from .profile_context_edit import ProfileContextDraftRequest, normalize
from .realtime_routes import create_realtime_router
from .repository import (
    BillSplitIdempotencyConflict,
    BillSplitNotFound,
    BillSplitNotPending,
    BillSplitSourceConflict,
    BillSplitStale,
    DraftNotFound,
    DraftNotPending,
    IdempotencyKeyConflict,
    ScenarioMismatch,
    ScenarioNotFound,
    StaleSnapshot,
    confirm_bill_split,
    confirm_plan,
    confirm_profile_context,
    confirm_profile_draft,
    create_scenario,
    get_scenario,
    get_scenarios_for_comparison,
    list_plans,
    write_audit_event,
)
from .seed import (
    EXPANDED_SEED_VERSION,
    cash_movement_vnd,
    list_demo_profiles,
    seed_demo_session,
    spending_vnd,
)
from .semantic.graph import semantic_catalog
from .semantic.query import SemanticQuery, execute_semantic_query
from .semantic.registry import LedgerDatasetNotFound, SemanticLayerError, query_metric
from .voice_routes import SpeechTurns, VoiceWorker, create_voice_router

PROFILE_DRAFT_TTL = timedelta(minutes=30)
PLAN_DRAFT_TTL = timedelta(minutes=30)
BILL_DRAFT_TTL = timedelta(minutes=30)
MAX_VND = 100_000_000_000  # bounded ceiling so a bad/untrusted amount can't silently pass through
MAX_HORIZON = timedelta(days=365 * 10)
MAX_ITEMS = 200
MAX_GOALS = 50


def _build_monthly_forecast(
    connection: Connection,
    session_id: str,
    snapshot: Snapshot,
) -> tuple[date, MonthlyForecast]:
    """Build the shared synthetic monthly forecast for an authenticated
    session and its current finance snapshot.

    Both the optional optimizer-tool gate and the mandatory plan-draft gate
    use this builder so they share the same eligible calendar month and
    forecast provenance.
    """
    eligible_month_start = _add_months(date(snapshot.as_of.year, snapshot.as_of.month, 1), 1)
    ledger_baseline = forecast_ledger(connection, session_id)
    return eligible_month_start, MonthlyForecast(
        snapshot_id=snapshot.id,
        month_start=eligible_month_start,
        predicted_income_vnd=ledger_baseline.predicted_income_vnd,
        predicted_expense_vnd=ledger_baseline.predicted_expense_vnd,
        predicted_cash_outflow_vnd=ledger_baseline.predicted_cash_outflow_vnd,
        source="synthetic_ledger",
        basis=ledger_baseline.basis,
        seed_version=ledger_baseline.seed_version,
    )


def _planning_forecast_payload(provenance: ForecastProvenance) -> dict[str, Any]:
    """JSON-safe, user-facing provenance from the typed ledger forecast tool."""
    return {
        "source": "ledger_transactions",
        "source_table": provenance.source_table,
        "history_scope": provenance.history_scope,
        "basis": provenance.basis,
        "seed_version": provenance.seed_version,
        "model_version": provenance.model_version,
        "method": provenance.method,
        "cutoff": provenance.cutoff.isoformat(),
        "horizon_start": provenance.horizon_start.isoformat(),
        "horizon_end": provenance.horizon_end.isoformat(),
        "coverage_start": provenance.coverage_start.isoformat(),
        "coverage_end": provenance.coverage_end.isoformat(),
        "complete_month_count": provenance.complete_month_count,
        "training_months": list(provenance.training_months),
        "backtest_fold_count": provenance.backtest_fold_count,
        "holdout": asdict(provenance.holdout),
        "personal_expense_metric": provenance.personal_expense_metric,
        "stress_outflow_metric": provenance.stress_outflow_metric,
    }


def _planning_workflow_payload(record: WorkflowRecord) -> dict[str, Any]:
    """Expose only validated planning fields, never the submitted text."""
    state = record.state
    missing_fields = []
    if not state.get("selected_goal_id"):
        missing_fields.append("goal")
    if not state.get("horizon_date"):
        missing_fields.append("horizon_date")
    return {
        "status": record.status,
        "snapshot_id": record.snapshot_id,
        "base_version": record.base_version,
        "missing_fields": missing_fields,
        "available_goals": state.get("available_goals", []),
        "selected_goal_id": state.get("selected_goal_id"),
        "horizon_date": state.get("horizon_date"),
        "forecast": state.get("forecast"),
        "metric_period": state.get("metric_period"),
        "scenario_ids": state.get("scenario_ids", []),
        "draft_id": state.get("draft_id"),
    }


class SafeSpendRequest(BaseModel):
    horizon_date: date


class DemoSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    profile_id: Literal["standard", "steady_salary", "variable_income", "tight_budget"] = "standard"
    ledger_variant: Literal["classic", "expanded"] = "classic"


class FinancialSummaryRequest(BaseModel):
    horizon_date: date


class OptimizeGoalsRequest(BaseModel):
    horizon_date: date
    # L6.1b route wiring (optional, additive -- see docs/api-contract.md's
    # "Đề xuất L6.1b" section). Omitted (the default): zero behavior change,
    # `optimizer.optimize_goals()` is called exactly as before this field
    # existed. Present: the route treats it as "stress-test this calendar
    # month" and builds a `forecast_risk.MonthlyForecast` for it using
    # `ledger_forecast.forecast_ledger()`'s own baseline figures (the median
    # of the last 3 complete ledger months) as a typical-month magnitude --
    # not a claim that `forecast_ledger()` specifically predicted this
    # month (its own `forecast_month` always falls in the same calendar
    # month as the session's `as_of`, which `forecast_risk.compare_monthly_
    # forecast_risk()` can never accept -- see docs/api-contract.md's
    # L6.1b section). The route 422s unless this field equals the nearest
    # eligible future month (the first full calendar month after `as_of`)
    # -- see the route body.
    forecast_month_start: date | None = None


class QueryMetricRequest(BaseModel):
    """v0.3 contract shape (IL01 wiring): forwarded almost verbatim into
    `semantic.registry.query_metric()`, which owns every domain-specific
    validation (metric membership, per-metric filter allowlist, category
    enum, period/compare syntax) -- this model only gates the raw shape,
    the same division of labor `query_metric()`'s own internal
    `_MetricRequestShape` already uses.
    """

    metric: Literal[
        "net_cashflow", "actual_expense", "savings_rate", "cash_outflow", "total_income"
    ]
    filters: dict[str, str] = Field(default_factory=dict)
    period: str
    compare: str | None = None
    source: Literal["planned", "ledger"] = "planned"
    metric_version: Literal["v1", "v2"] = "v1"
    group_by: Literal["date", "category", "month"] | None = None


class ForecastCashflowRequest(BaseModel):
    horizon_date: date


class SemanticQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    snapshot_id: str = Field(min_length=1, max_length=36)
    query: SemanticQuery


class SemanticAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    snapshot_id: str = Field(min_length=1, max_length=36)
    question: str = Field(min_length=1, max_length=500)


def _semantic_answer(result: dict[str, Any], query: dict[str, Any]) -> str:
    operation = result["operation"]
    filters = []
    category = query.get("category")
    if category:
        filters.append(f"danh mục {CATEGORY_LABELS.get(category, category)}")
    if query.get("direction"):
        filters.append("giao dịch thu" if query["direction"] == "income" else "giao dịch chi")
    transaction_type = query.get("transaction_type")
    if transaction_type:
        labels = {
            "expense": "chi tiêu",
            "internal_transfer": "chuyển nội bộ",
            "refund": "hoàn tiền",
            "debt_principal_repayment": "trả gốc nợ",
            "paid_on_behalf": "chi hộ",
            "receivable": "thu hồi phải thu",
            "salary_income": "lương",
            "freelance_income": "thu nhập tự do",
            "allowance_income": "trợ cấp",
        }
        filters.append(f"loại {labels.get(transaction_type, transaction_type)}")
    filter_note = f" ({', '.join(filters)})" if filters else ""
    if operation == "forecast":
        return (
            f"Dự báo giả lập tháng {result['forecast_month']}: "
            f"thu nhập {result['predicted_income_vnd']:,} VND, "
            f"chi tiêu cá nhân {result['predicted_expense_vnd']:,} VND, "
            f"tiền ra {result['predicted_cash_outflow_vnd']:,} VND."
        )
    if operation == "metric":
        labels = {
            "total_income": "Tổng thu nhập",
            "actual_expense": "Chi tiêu thực tế",
            "cash_outflow": "Tiền ra",
            "net_cashflow": "Dòng tiền ròng",
            "savings_rate": "Tỷ lệ tiết kiệm",
        }
        value = result["value"]
        if value is None:
            return "Kỳ này không có thu nhập để tính tỷ lệ tiết kiệm."
        amount = f"{value:.1%}" if result["unit"] == "ratio" else f"{value:,} VND"
        groups = result.get("groups") or []
        breakdown = "\n".join(f"{group['key']}: {group['value']:,} VND" for group in groups)
        return (
            f"{labels[result['metric']]} trong dữ liệu demo từ {result['period_start']} "
            f"đến {result['period_end']}{filter_note}: {amount}."
            + (f"\n{breakdown}" if breakdown else "")
        )
    period = result["period"]
    scope = f"trong dữ liệu demo từ {period['start_date']} đến {period['end_date']}{filter_note}"
    if operation == "top_counterparties":
        return counterparty_answer_text(
            result, label=f"dữ liệu demo từ {period['start_date']} đến {period['end_date']}{filter_note}"
        )
    if operation == "count":
        groups = result.get("groups") or []
        breakdown = "\n".join(f"{group['key']}: {group['count']}" for group in groups)
        return f"Có {result['count']} giao dịch {scope}." + (f"\n{breakdown}" if breakdown else "")
    rows = result["transactions"]
    if not rows:
        return f"Không có giao dịch khớp bộ lọc {scope}."
    lines = "\n".join(
        f"{row['date']} · {row['category']} · "
        f"{'Thu' if row['direction'] == 'income' else 'Chi'} {row['amount_vnd']:,} VND"
        for row in rows
    )
    return f"Hiển thị {len(rows)} trên {result['count']} giao dịch {scope}.\n{lines}"


class AgentTurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    input_text: str = Field(min_length=1, max_length=2_000, strict=True)
    snapshot_id: str = Field(min_length=1, max_length=36, strict=True)
    workflow_id: str | None = Field(default=None, min_length=1, max_length=36, strict=True)
    workflow_revision: int | None = Field(default=None, ge=0, strict=True)
    request_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _nonblank_text(self) -> "AgentTurnRequest":
        if not self.input_text:
            raise ValueError("input_text must not be blank")
        if (self.workflow_id is None) != (self.workflow_revision is None):
            raise ValueError("workflow_id and workflow_revision must be supplied together")
        if self.workflow_id is not None:
            try:
                uuid.UUID(self.workflow_id)
            except ValueError as exc:
                raise ValueError("workflow_id must be a server-issued UUID") from exc
        return self


class ConversationTurnRequest(AgentTurnRequest):
    attachment_id: str | None = Field(default=None, min_length=1, max_length=36, strict=True)


class CompareOptionsRequest(BaseModel):
    scenario_ids: list[str] = Field(min_length=2, max_length=5)
    horizon_date: date

    @model_validator(mode="after")
    def _distinct_scenarios(self) -> "CompareOptionsRequest":
        if len(set(self.scenario_ids)) != len(self.scenario_ids):
            raise ValueError("scenario_ids must be distinct")
        return self


class PurchaseRequest(BaseModel):
    # strict=True on every VND field: untrusted callers (voice transcript,
    # uploaded CSV, OCR, model output) must send a real JSON integer, never a
    # numeric string -- Pydantic's default lax mode would silently coerce
    # "25000000" to 25000000, which is exactly the kind of untrusted-input
    # laxness AGENTS.md's server-boundary-validation invariant forbids.
    amount_vnd: int = Field(gt=0, le=MAX_VND, strict=True)
    payment_type: str
    purchase_date: date
    horizon_date: date
    term_months: int | None = Field(default=None, ge=1, le=60, strict=True)
    total_fees_vnd: int | None = Field(default=None, ge=0, le=MAX_VND, strict=True)
    first_due_date: date | None = None


class PlanDraftRequest(BaseModel):
    """v0.2 contract shape (B07.1): a plan draft is built from an already
    computed-and-stored `scenario_id` (from `/tools/simulate-purchase` or
    `/tools/optimize-goals`), never from money fields the client re-sends.
    This is a deliberate hard cutover from the old flat `PurchaseRequest`+
    `note` body `POST /plans/drafts` used to accept -- see HANDOFF.md for
    why (no FE call site depended on the old shape yet; same precedent as
    B04 removing `PATCH /profile` outright instead of keeping two paths).
    """

    scenario_id: str = Field(min_length=1, max_length=36)
    note: str = Field(default="", max_length=500)
    base_snapshot_id: str = Field(min_length=1, max_length=36)
    base_version: int = Field(ge=1, strict=True)


class CashflowItemInput(BaseModel):
    kind: Literal["income", "expense"]
    amount_vnd: int = Field(gt=0, le=MAX_VND, strict=True)
    due_date: date
    label: str = Field(min_length=1, max_length=100)
    recurrence: Literal["none", "monthly"] = "none"
    essential: bool = False


class GoalInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    target_vnd: int = Field(gt=0, le=MAX_VND, strict=True)
    funded_vnd: int = Field(ge=0, le=MAX_VND, strict=True)
    deadline: date
    priority: int = Field(ge=1, le=5, strict=True)
    hard_deadline: bool = False

    @model_validator(mode="after")
    def _funded_within_target(self) -> "GoalInput":
        if self.funded_vnd > self.target_vnd:
            raise ValueError("funded_vnd must not exceed target_vnd")
        return self


_BillCode = Annotated[
    str,
    Field(min_length=1, max_length=40, strict=True, pattern=r"^[A-Za-z0-9_-]+$"),
]


class BillParticipantInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    participant_id: _BillCode


class BillItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: _BillCode
    amount_vnd: int = Field(gt=0, le=MAX_VND, strict=True)
    owner_participant_ids: list[_BillCode] = Field(min_length=1, max_length=32)


class BillSplitDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_transaction_id: str = Field(min_length=36, max_length=36, strict=True)
    payer_participant_id: _BillCode
    participants: list[BillParticipantInput] = Field(min_length=2, max_length=32)
    items: list[BillItemInput] = Field(min_length=1, max_length=50)
    base_snapshot_id: str = Field(min_length=1, max_length=36, strict=True)
    base_version: int = Field(ge=1, strict=True)

    @model_validator(mode="after")
    def _validate_bill_identifiers(self) -> "BillSplitDraftRequest":
        try:
            uuid.UUID(self.source_transaction_id)
        except ValueError as exc:
            raise ValueError("source_transaction_id must be a ledger transaction UUID") from exc
        participant_ids = [participant.participant_id for participant in self.participants]
        if len(set(participant_ids)) != len(participant_ids):
            raise ValueError("participant IDs must be unique")
        if self.payer_participant_id not in participant_ids:
            raise ValueError("payer_participant_id must identify a participant")
        item_ids = [item.item_id for item in self.items]
        if len(set(item_ids)) != len(item_ids):
            raise ValueError("item IDs must be unique")
        participant_id_set = set(participant_ids)
        used_participants: set[str] = set()
        for item in self.items:
            owner_ids = item.owner_participant_ids
            if len(set(owner_ids)) != len(owner_ids):
                raise ValueError("owner participant IDs must be unique per item")
            if not set(owner_ids).issubset(participant_id_set):
                raise ValueError("item owner must identify a declared participant")
            used_participants.update(owner_ids)
        if used_participants != participant_id_set:
            raise ValueError("each participant must own at least one item share")
        return self


class ProfileDraftRequest(BaseModel):
    """Whole-profile replacement, not a patch: client re-sends the full edited
    profile it built from a fetched snapshot (contract v0.2 "ProfileDraftRequest").
    """

    balance_vnd: int = Field(ge=0, le=MAX_VND, strict=True)
    reserve_vnd: int = Field(ge=0, le=MAX_VND, strict=True)
    as_of: date
    items: list[CashflowItemInput] = Field(default_factory=list, max_length=MAX_ITEMS)
    goals: list[GoalInput] = Field(default_factory=list, max_length=MAX_GOALS)
    base_snapshot_id: str = Field(min_length=1, max_length=36)
    base_version: int = Field(ge=1, strict=True)

    @model_validator(mode="after")
    def _bounded_calendar(self) -> "ProfileDraftRequest":
        horizon_limit = self.as_of + MAX_HORIZON
        for item in self.items:
            if item.due_date < self.as_of:
                raise ValueError("cashflow item due_date cannot precede as_of")
            if item.due_date > horizon_limit:
                raise ValueError("cashflow item due_date exceeds bounded horizon")
        for goal in self.goals:
            if goal.deadline > horizon_limit:
                raise ValueError("goal deadline exceeds bounded horizon")
        return self


class _RateLimiter:
    """Process-local sliding-window limiter (B04.1).

    Single-instance only -- adequate for the demo deployment target today,
    not a distributed rate limit. Documented as a known limitation rather
    than implied to be production-grade.
    """

    def __init__(self, *, limit: int, window_seconds: float) -> None:
        self._limit = max(1, limit)
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        hits = self._hits[key]
        while hits and now - hits[0] > self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            return False
        hits.append(now)
        return True


class _ConversationLockPool:
    """Bounded nonblocking single-process guard for saved-chat turn execution."""

    def __init__(self, capacity: int = 1024) -> None:
        self._capacity = capacity
        self._guard = Lock()
        self._locks: dict[str, Lock] = {}

    def acquire(self, key: str) -> LockType | None:
        with self._guard:
            lock = self._locks.get(key)
            if lock is None:
                if len(self._locks) >= self._capacity:
                    idle_key = next(
                        (candidate for candidate, current in self._locks.items() if not current.locked()),
                        None,
                    )
                    if idle_key is None:
                        return None
                    del self._locks[idle_key]
                lock = Lock()
                self._locks[key] = lock
            if not lock.acquire(blocking=False):
                return None
            return lock

    def release(self, key: str, lock: LockType) -> None:
        with self._guard:
            if self._locks.get(key) is lock and lock.locked():
                lock.release()


def _trust_proxy_headers_enabled() -> bool:
    """Whether `X-Forwarded-For` may be trusted as the real client IP.

    `X-Forwarded-For` is client-controlled and trivially spoofable: any
    caller can send a fresh value on every request and reset its own
    rate-limit bucket, which would make trusting it by default *worse* than
    the raw-socket-IP behavior it would replace (it would defeat rate
    limiting entirely rather than merely mis-scope it). The header only
    becomes trustworthy once a known reverse proxy sits in front of this
    process and itself sets/overwrites the header on every request before
    it reaches us -- something this process cannot verify on its own.

    So this is an explicit, off-by-default deployment decision rather than
    a silent default: set `FINTWIN_TRUST_PROXY_HEADERS=1` (or `true`/`yes`/
    `on`) only when actually deployed behind such a proxy (the public
    release target per docs/release-gates.md G6). Local/dev and any
    deployment without a trusted proxy must leave it unset, which preserves
    today's raw-socket-IP behavior exactly.
    """
    return os.environ.get("FINTWIN_TRUST_PROXY_HEADERS", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _client_ip_for_rate_limit(http_request: Request, *, trust_proxy_headers: bool) -> str:
    """Rate-limit key for `POST /demo/session`: the proxy-reported client IP
    when explicitly trusted (see `_trust_proxy_headers_enabled`), else the
    raw socket IP exactly as before."""
    if trust_proxy_headers:
        forwarded = http_request.headers.get("x-forwarded-for")
        if forwarded:
            first_hop = forwarded.split(",")[0].strip()
            if first_hop:
                return first_hop
    return http_request.client.host if http_request.client else "unknown"


def _aware(value: datetime) -> datetime:
    """SQLite round-trips DateTime(timezone=True) as a naive datetime; treat
    a naive value as UTC (the only timezone this app ever writes) instead of
    letting a naive/aware comparison raise."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _database_url(explicit: str | None) -> str:
    resolved = (
        explicit
        or os.environ.get("FINTWIN_DATABASE_URL")
        or os.environ.get("FINTWIN_POSTGRES_URL")
    )
    if resolved:
        return resolved
    db_path = os.environ.get("FINTWIN_DB_PATH", "./fintwin.db")
    return f"sqlite+pysqlite:///{db_path}"


_INTERPRETER_FROM_ENV: Any = object()
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def _interpreter_from_env() -> LlmIntentInterpreter | None:
    client = client_from_env()
    return LlmIntentInterpreter(client) if client is not None else None


def _planning_command_lacks_goal(command: PlanningCommand) -> bool:
    """No goal and no option chosen, and nothing the rules flagged as invalid."""
    return (
        command.goal_id is None
        and command.draft_option is None
        and not command.invalid_date
        and not command.ambiguous_goal
    )


def _llm_starts_planning(intent: TextIntent, interpretation: Interpretation | None) -> bool:
    """The model may open planning only where the rules found nothing concrete.

    A rule "purchase" without an amount is usually the draft marker "lập kế
    hoạch" matching a goal-planning sentence, so it may yield as well.
    """
    if interpretation is None or interpretation.planning is None:
        return False
    if intent.kind == "unknown":
        return True
    return intent.kind == "purchase" and (
        intent.purchase is None or intent.purchase.amount_vnd is None
    )


_PAYMENT_LABELS = {"cash": "trả thẳng", "installment": "trả góp", "defer": "trì hoãn"}


def _understood_purchase_text(purchase: PurchaseArguments) -> str:
    """Echo the inputs the model extracted so a mis-heard amount is visible."""
    parts = [
        f"mua {format_vnd(purchase.amount_vnd, channel='text')}"
        if purchase.amount_vnd is not None
        else None,
        _PAYMENT_LABELS.get(purchase.payment_type or "", "chưa rõ cách trả"),
        f"ngày mua {format_date(purchase.purchase_date, channel='text')}"
        if purchase.purchase_date
        else None,
        f"tính đến {format_date(purchase.horizon_date, channel='text')}"
        if purchase.horizon_date
        else None,
    ]
    if purchase.payment_type == "installment":
        parts.extend(
            (
                f"{purchase.term_months} tháng" if purchase.term_months else None,
                f"tổng phí {format_vnd(purchase.total_fees_vnd, channel='text')}"
                if purchase.total_fees_vnd is not None
                else None,
                f"kỳ đầu {format_date(purchase.first_due_date, channel='text')}"
                if purchase.first_due_date
                else None,
            )
        )
    return "Mình hiểu yêu cầu là: " + ", ".join(part for part in parts if part) + ". "


def _compose_template_reply(
    fallback: str, facts: FactSet, *, user_text: str, as_of: date
) -> str:
    """Run the fixed, fact-backed reply through the composer."""
    return compose(
        draft=None,
        fallback=fallback,
        facts=facts,
        user_text=user_text,
        channel="text",
        as_of=as_of,
        allowed_write_claims=frozenset(),
    ).text


def _date_value(value: Any) -> date | None:
    return date.fromisoformat(value) if isinstance(value, str) and value else None


def _purchase_from_scenario(scenario: dict[str, Any]) -> PurchaseArguments:
    """Read the echoed purchase slots back from the simulation tool result."""
    assumptions = scenario["assumptions"]
    result = scenario["result"]
    return PurchaseArguments(
        amount_vnd=result["amount_vnd"],
        payment_type=result["payment_type"],
        purchase_date=_date_value(assumptions.get("purchase_date")),
        horizon_date=_date_value(assumptions.get("horizon_date")),
        term_months=assumptions.get("term_months"),
        total_fees_vnd=assumptions.get("total_fees_vnd"),
        first_due_date=_date_value(assumptions.get("first_due_date")),
    )


def _purchase_fact_set(scenario: dict[str, Any], turn_id: int) -> FactSet:
    """Create the response facts from the same simulation result sent to UI."""
    result = scenario["result"]
    assumptions = scenario["assumptions"]
    facts = [
        Fact("f1", "số tiền mua", "money_vnd", result["amount_vnd"]),
        Fact("f2", "phí trả góp", "money_vnd", result["fees_vnd"]),
        Fact("f3", "tổng chi phí", "money_vnd", result["total_cost_vnd"]),
        Fact("f4", "số dư thấp nhất", "money_vnd", result["minimum_balance_vnd"]),
        Fact("f5", "thiếu so với quỹ dự trữ", "money_vnd", result["reserve_shortfall_vnd"]),
    ]
    for key, label in (
        ("purchase_date", "ngày mua"),
        ("horizon_date", "ngày tính đến"),
        ("first_due_date", "ngày đến hạn kỳ đầu"),
    ):
        value = _date_value(assumptions.get(key))
        if value is not None:
            facts.append(Fact(f"f{len(facts) + 1}", label, "date", value))
    term_months = assumptions.get("term_months")
    if term_months is not None:
        facts.append(Fact(f"f{len(facts) + 1}", "số tháng trả góp", "count", term_months))
    return FactSet(scenario["snapshot_id"], turn_id, facts)


def _comparison_fact_set(
    comparison: dict[str, Any], turn_id: int
) -> tuple[FactSet, dict[str, str]]:
    """Create facts and stable references from the comparison tool result."""
    facts: list[Fact] = []
    references: dict[str, str] = {}

    def add(key: str, label: str, kind: str, value: Any) -> None:
        if value is None:
            return
        fact_id = f"f{len(facts) + 1}"
        facts.append(Fact(fact_id, label, kind, value))  # type: ignore[arg-type]
        references[key] = fact_id

    add("horizon_date", "ngày tính đến", "date", comparison["horizon_date"])
    for index, option in enumerate(comparison["options"]):
        result = option["result"]
        assumptions = option["assumptions"]
        prefix = f"option.{index}"
        for key, label in (
            ("amount_vnd", "số tiền mua"),
            ("fees_vnd", "phí trả góp"),
            ("total_cost_vnd", "tổng chi phí"),
            ("minimum_balance_vnd", "số dư thấp nhất"),
            ("reserve_shortfall_vnd", "thiếu so với quỹ dự trữ"),
        ):
            if key in result:
                add(f"{prefix}.result.{key}", label, "money_vnd", result[key])
        for key, label in (
            ("purchase_date", "ngày mua"),
            ("horizon_date", "ngày tính đến"),
            ("first_due_date", "ngày đến hạn kỳ đầu"),
            ("defer_date", "ngày hoãn mua"),
        ):
            if assumptions.get(key) is not None:
                add(f"{prefix}.assumptions.{key}", label, "date", assumptions[key])
        if assumptions.get("term_months") is not None:
            add(
                f"{prefix}.assumptions.term_months",
                "số tháng trả góp",
                "count",
                assumptions["term_months"],
            )
    return FactSet(comparison["snapshot_id"], turn_id, facts), references


def _compare_inputs_from_result(inputs: CompareInputs, comparison: dict[str, Any]) -> CompareInputs:
    """Use the stored assumptions and results for the comparison echo."""
    options = comparison["options"]
    first = options[0]
    first_assumptions = first["assumptions"]
    first_result = first["result"]
    by_payment = {option["result"]["payment_type"]: option for option in options}
    installment = by_payment.get("installment")
    deferred = by_payment.get("defer")
    installment_assumptions = installment["assumptions"] if installment else {}
    installment_result = installment["result"] if installment else {}
    defer_assumptions = deferred["assumptions"] if deferred else {}
    return CompareInputs(
        options=tuple(option["result"]["payment_type"] for option in options),
        amount_vnd=first_result["amount_vnd"],
        purchase_date=date.fromisoformat(first_assumptions["purchase_date"]),
        horizon_date=date.fromisoformat(comparison["horizon_date"]),
        term_months=installment_assumptions.get("term_months"),
        total_fees_vnd=installment_result.get("fees_vnd"),
        first_due_date=_date_value(installment_assumptions.get("first_due_date")),
        defer_date=_date_value(defer_assumptions.get("defer_date")),
        assumed=inputs.assumed,
    )


def _purchase_from_compare_inputs(inputs: CompareInputs) -> PurchaseArguments:
    return PurchaseArguments(
        amount_vnd=inputs.amount_vnd,
        payment_type=None,
        purchase_date=inputs.purchase_date,
        horizon_date=inputs.horizon_date,
        term_months=inputs.term_months,
        total_fees_vnd=inputs.total_fees_vnd,
        first_due_date=inputs.first_due_date,
    )


def create_app(
    database_url: str | None = None,
    *,
    intent_interpreter: LlmIntentInterpreter | None = _INTERPRETER_FROM_ENV,
    conversation_client: JsonChatClient | None = _INTERPRETER_FROM_ENV,
    agent_core_client: Any = _INTERPRETER_FROM_ENV,
    agent_tool_registry: Any = _INTERPRETER_FROM_ENV,
) -> FastAPI:
    """Build the API. ``intent_interpreter`` defaults to the FINTWIN_LLM_* settings;
    pass ``None`` to disable the LLM fallback or a fake for tests."""
    if intent_interpreter is _INTERPRETER_FROM_ENV:
        intent_interpreter = _interpreter_from_env()
    if conversation_client is _INTERPRETER_FROM_ENV:
        conversation_client = client_from_env()
    if agent_core_client is _INTERPRETER_FROM_ENV:
        # Only a client that can do function calling may run the agent core (FINTWIN_AGENT_CORE=1).
        agent_core_client = (
            conversation_client if hasattr(conversation_client, "complete_with_tools") else None
        )
    engine: Engine = create_engine(_database_url(database_url), future=True)
    metadata.create_all(engine, checkfirst=True)

    app = FastAPI(title="FinTwin Live API", version="0.2.0")

    # Real gap found during the F04 workspace slice (see HANDOFF.md): this
    # app had no CORS handling at all, which only worked in dev/Docker
    # because a same-origin proxy (Vite's dev proxy, or Nginx in Compose)
    # sat in front. A direct cross-origin FE deploy would fail without this.
    # Origin is env-configurable (never a wildcard with credentialed
    # requests) so a public deploy can set it to its real FE origin.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[os.environ.get("FINTWIN_WEB_ORIGIN", "http://localhost:5173")],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    rate_limiter = _RateLimiter(
        limit=int(os.environ.get("FINTWIN_DEMO_SESSION_RATE_LIMIT", "20")),
        window_seconds=float(os.environ.get("FINTWIN_DEMO_SESSION_RATE_WINDOW_S", "60")),
    )
    trust_proxy_headers = _trust_proxy_headers_enabled()
    agent_turn_limiter = _RateLimiter(
        limit=int(os.environ.get("FINTWIN_AGENT_TURN_RATE_LIMIT", "30")),
        window_seconds=float(os.environ.get("FINTWIN_AGENT_TURN_RATE_WINDOW_S", "60")),
    )
    turn_replay = TurnReplay()
    conversation_turn_replay = TurnReplay()
    conversation_turn_locks = _ConversationLockPool()
    voice_worker = VoiceWorker.from_env()
    speech_turns = SpeechTurns()
    # Short-lived purchase/compare slots so a follow-up keeps the price and
    # terms said in earlier turns (docs/agent-README.md section 4.1).
    purchase_frames = FrameStore()
    # Process-local, bounded; a restart only forgets the follow-up shortcut (agent/topic.py).
    topic_store = TopicStore()
    shown_options = OptionMemory()
    # Process-wide cap on paid model calls: per-session limits alone do not
    # bound cost because anyone can open more demo sessions.
    llm_call_limiter = _RateLimiter(
        limit=int(os.environ.get("FINTWIN_LLM_GLOBAL_RATE_LIMIT", "60")),
        window_seconds=float(os.environ.get("FINTWIN_LLM_GLOBAL_RATE_WINDOW_S", "60")),
    )
    bill_vision_limiter = _RateLimiter(limit=10, window_seconds=60)

    def _llm_interpret(
        text: str, *, as_of: date, goal_names: tuple[str, ...], planning_in_progress: bool
    ) -> Interpretation | None:
        """Ask the model, or ``None`` when it is off or the global budget is spent."""
        if intent_interpreter is None or not llm_call_limiter.allow("global"):
            return None
        return intent_interpreter.interpret(
            text,
            as_of=as_of,
            goal_names=goal_names,
            planning_in_progress=planning_in_progress,
        )

    @contextmanager
    def db():
        connection = engine.connect()
        try:
            yield connection
        finally:
            connection.close()

    def _record_audit(
        event_type: str,
        session_id: str,
        *,
        object_id: str | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        """Write one `audit_events` row in its own, already-committed
        transaction (B07.4). Used from an `except` block *after* a main
        transaction (e.g. `confirm_plan`) has already raised and rolled
        back -- writing the audit row inside that same transaction would
        undo it along with everything else, so a conflict/not-found
        rejection is always audited here instead, separately.
        """
        with engine.begin() as connection:
            write_audit_event(
                connection,
                session_id=session_id,
                event_type=event_type,
                request_id=str(uuid4()),
                object_id=object_id,
                metadata=metadata,
            )

    def current_session(authorization: str | None = Header(default=None)) -> Row:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="bearer token required")
        token = authorization.removeprefix("Bearer ")
        digest = hashlib.sha256(token.encode()).hexdigest()
        with db() as connection:
            row = connection.execute(
                select(sessions).where(sessions.c.token_hash == digest)
            ).first()
        if row is None:
            raise HTTPException(status_code=401, detail="invalid session")
        if row.status != "active" or _aware(row.expires_at) <= datetime.now(UTC):
            raise HTTPException(status_code=401, detail="session expired")
        return row

    app.include_router(create_ledger_router(engine, current_session, _record_audit))
    app.include_router(create_realtime_router(current_session))
    app.include_router(create_voice_router(current_session, voice_worker, speech_turns))

    def _load_profile(connection: Connection, session_id: str) -> dict[str, Any]:
        session_row = connection.execute(
            select(sessions.c.version, sessions.c.current_snapshot_id).where(
                sessions.c.id == session_id
            )
        ).one()
        snapshot_row = connection.execute(
            select(financial_snapshots).where(
                financial_snapshots.c.id == session_row.current_snapshot_id
            )
        ).one()
        item_rows = connection.execute(
            select(cashflow_items).where(cashflow_items.c.snapshot_id == snapshot_row.id)
        ).all()
        goal_rows = connection.execute(
            select(goals).where(goals.c.snapshot_id == snapshot_row.id)
        ).all()
        return {
            "snapshot_id": snapshot_row.id,
            "version": session_row.version,
            "as_of": snapshot_row.as_of_date.isoformat(),
            "balance_vnd": snapshot_row.balance_vnd,
            "reserve_vnd": snapshot_row.reserve_vnd,
            "items": [
                {
                    "kind": r.kind,
                    "amount_vnd": r.amount_vnd,
                    "due_date": r.due_date.isoformat(),
                    "recurrence": r.recurrence,
                    "essential": r.essential,
                    "label": r.label,
                }
                for r in item_rows
            ],
            "goals": [
                {
                    # B06: a stable id a goal-optimizer result can key its
                    # per-goal `allocation`/`unmet_goals` entries on. Additive
                    # only -- `GoalInput` (the profile-draft request shape)
                    # still never accepts an `id` field, since goal ids are
                    # always server-generated on confirm, never client-chosen.
                    "id": g.id,
                    "name": g.name,
                    "target_vnd": g.target_vnd,
                    "funded_vnd": g.funded_vnd,
                    "deadline": g.deadline.isoformat(),
                    "priority": g.priority,
                    "hard_deadline": g.hard_deadline,
                }
                for g in goal_rows
            ],
        }

    def _finance_snapshot(profile: dict[str, Any]) -> Snapshot:
        # B05.1 fix: carry `recurrence` through into the engine's CashItem so
        # a stored "monthly" row actually repeats every month up to whatever
        # horizon a caller asks for, instead of firing only once on its own
        # due_date (the documented gap -- see HANDOFF.md's B04 entry and
        # docs/release-plan-be.md B05.1). Expansion itself happens once, in
        # `finance.cashflow()`/`_occurrences()`, not duplicated here.
        items = tuple(
            CashItem(
                date.fromisoformat(it["due_date"]),
                it["amount_vnd"] if it["kind"] == "income" else -it["amount_vnd"],
                it["label"],
                it.get("recurrence", "none"),
            )
            for it in profile["items"]
        )
        return Snapshot(
            profile["snapshot_id"],
            date.fromisoformat(profile["as_of"]),
            profile["balance_vnd"],
            profile["reserve_vnd"],
            items,
        )

    def _simulate(snapshot: Snapshot, request: PurchaseRequest) -> dict:
        try:
            return simulate_purchase(snapshot, **request.model_dump(exclude={"note"}))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/demo/profiles")
    def demo_profiles():
        """List the fixed synthetic profile catalog; no session data is exposed."""
        return {"profiles": list_demo_profiles(), "basis": "synthetic"}

    @app.post("/demo/session")
    def create_demo_session(
        http_request: Request, body: DemoSessionRequest | None = None
    ):
        client_key = _client_ip_for_rate_limit(
            http_request, trust_proxy_headers=trust_proxy_headers
        )
        if not rate_limiter.allow(client_key):
            raise HTTPException(status_code=429, detail="too many session requests; slow down")
        session_id, snapshot_id = str(uuid4()), str(uuid4())
        with engine.begin() as connection:
            result = seed_demo_session(
                connection,
                session_id=session_id,
                snapshot_id=snapshot_id,
                profile_id=body.profile_id if body else "standard",
                ledger_variant=body.ledger_variant if body else "classic",
            )
        return {
            "session_id": result.session_id,
            "token": result.token,
            "snapshot_id": result.snapshot_id,
            "version": result.version,
            "profile_id": result.profile_id,
            "ledger_variant": result.ledger_variant,
            "basis": "synthetic",
            "history_start": result.history_start.isoformat() if result.history_start else None,
            "history_end": result.history_end.isoformat() if result.history_end else None,
            "transaction_count": result.transaction_count,
        }

    @app.get("/ledger/history")
    def demo_ledger_history(session: Annotated[Row, Depends(current_session)]):
        """Read this session's fixed mock history and monthly rollups.

        Old sessions created before the mock-ledger schema was introduced do
        not have a dataset row; they remain usable for the original finance
        tools and receive a 404 here instead of fabricated history.
        """
        with db() as connection:
            dataset = connection.execute(
                select(demo_datasets).where(demo_datasets.c.session_id == session.id)
            ).first()
            if dataset is None:
                raise HTTPException(status_code=404, detail="demo history is not available")

            snapshot = connection.execute(
                select(financial_snapshots.c.balance_vnd).where(
                    financial_snapshots.c.session_id == session.id,
                    financial_snapshots.c.id == dataset.snapshot_id,
                )
            ).first()
            if snapshot is None:
                raise HTTPException(status_code=503, detail="demo history snapshot is unavailable")

            rows = connection.execute(
                select(
                    ledger_transactions,
                    canonical_transaction_type_expression().label("transaction_type"),
                )
                .select_from(
                    ledger_transactions.outerjoin(
                        ledger_transaction_semantics,
                        ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
                    ).outerjoin(
                        ledger_extended_transaction_semantics,
                        ledger_extended_transaction_semantics.c.transaction_id
                        == ledger_transactions.c.id,
                    )
                )
                .where(
                    ledger_transactions.c.session_id == session.id,
                    ledger_transactions.c.dataset_id == dataset.id,
                )
                .order_by(ledger_transactions.c.transaction_date, ledger_transactions.c.id)
            ).all()
            account_rows = connection.execute(
                select(
                    ledger_accounts.c.id,
                    ledger_accounts.c.account_key,
                    ledger_accounts.c.opening_balance_vnd,
                    ledger_transaction_accounts.c.row_key,
                )
                .select_from(
                    ledger_transaction_accounts.join(
                        ledger_accounts,
                        and_(
                            ledger_accounts.c.id == ledger_transaction_accounts.c.account_id,
                            ledger_accounts.c.session_id == ledger_transaction_accounts.c.session_id,
                            ledger_accounts.c.dataset_id == ledger_transaction_accounts.c.dataset_id,
                        ),
                    )
                )
                .where(
                    ledger_transaction_accounts.c.session_id == session.id,
                    ledger_transaction_accounts.c.dataset_id == dataset.id,
                )
            ).all()
            transfer_rows = connection.execute(
                select(ledger_transfer_pairs).where(
                    ledger_transfer_pairs.c.session_id == session.id,
                    ledger_transfer_pairs.c.dataset_id == dataset.id,
                )
            ).all()
            refund_rows = connection.execute(
                select(ledger_refund_links).where(
                    ledger_refund_links.c.session_id == session.id,
                    ledger_refund_links.c.dataset_id == dataset.id,
                )
            ).all()
            receivable_rows = connection.execute(
                select(ledger_receivables).where(
                    ledger_receivables.c.session_id == session.id,
                    ledger_receivables.c.dataset_id == dataset.id,
                )
            ).all()
            collection_rows = connection.execute(
                select(
                    ledger_receivable_collections.c.receivable_id,
                    ledger_receivable_collections.c.row_key,
                    ledger_receivable_collections.c.amount_vnd,
                    ledger_receivables.c.paid_on_behalf_row_key,
                )
                .select_from(
                    ledger_receivable_collections.join(
                        ledger_receivables,
                        and_(
                            ledger_receivables.c.id == ledger_receivable_collections.c.receivable_id,
                            ledger_receivables.c.session_id == ledger_receivable_collections.c.session_id,
                            ledger_receivables.c.dataset_id == ledger_receivable_collections.c.dataset_id,
                        ),
                    )
                )
                .where(
                    ledger_receivable_collections.c.session_id == session.id,
                    ledger_receivable_collections.c.dataset_id == dataset.id,
                )
            ).all()
            bill_split_rows = connection.execute(
                select(ledger_bill_splits).where(
                    ledger_bill_splits.c.session_id == session.id,
                    ledger_bill_splits.c.dataset_id == dataset.id,
                )
            ).all()

        expanded = dataset.seed_version == EXPANDED_SEED_VERSION
        transaction_by_row_key = {row.row_key: row for row in rows}
        account_by_row_key = {row.row_key: row for row in account_rows}
        # The account query repeats each account once per assigned movement;
        # keep one stable presentation row and initialize its running balance.
        account_summaries = {
            row.id: {
                "account_id": row.id,
                "account_key": row.account_key,
                "opening_balance_vnd": row.opening_balance_vnd,
                "closing_balance_vnd": row.opening_balance_vnd,
            }
            for row in account_rows
        }
        transfer_by_row_key = {}
        transfers = []
        for transfer in transfer_rows:
            outgoing = transaction_by_row_key[transfer.outgoing_row_key]
            incoming = transaction_by_row_key[transfer.incoming_row_key]
            transfer_by_row_key[transfer.outgoing_row_key] = {
                "transfer_code": transfer.transfer_code,
                "paired_transaction_id": incoming.id,
            }
            transfer_by_row_key[transfer.incoming_row_key] = {
                "transfer_code": transfer.transfer_code,
                "paired_transaction_id": outgoing.id,
            }
            transfers.append(
                {
                    "transfer_code": transfer.transfer_code,
                    "transaction_date": outgoing.transaction_date.isoformat(),
                    "amount_vnd": outgoing.amount_vnd,
                    "outgoing_transaction_id": outgoing.id,
                    "incoming_transaction_id": incoming.id,
                    "source_account_id": transfer.source_account_id,
                    "destination_account_id": transfer.destination_account_id,
                }
            )
        refund_origin_by_row_key = {}
        refund_ids_by_origin_row_key: dict[str, list[str]] = {}
        for refund in refund_rows:
            original = transaction_by_row_key[refund.original_row_key]
            refund_transaction = transaction_by_row_key[refund.refund_row_key]
            refund_origin_by_row_key[refund.refund_row_key] = {
                "original_transaction_id": original.id,
                "refund_amount_vnd": refund.amount_vnd,
            }
            refund_ids_by_origin_row_key.setdefault(refund.original_row_key, []).append(
                refund_transaction.id
            )
        receivable_by_origin_row_key = {}
        receivable_summaries = {}
        for receivable in receivable_rows:
            origin = transaction_by_row_key[receivable.paid_on_behalf_row_key]
            receivable_by_origin_row_key[receivable.paid_on_behalf_row_key] = receivable.id
            receivable_summaries[receivable.id] = {
                "receivable_id": receivable.id,
                "paid_on_behalf_transaction_id": origin.id,
                "amount_vnd": receivable.amount_vnd,
                "collected_vnd": 0,
                "outstanding_vnd": receivable.amount_vnd,
                "collections": [],
            }
        bill_split_by_row_key = {}
        bill_splits = []
        for bill_split in bill_split_rows:
            source = transaction_by_row_key[bill_split.source_row_key]
            allocations = bill_split.allocations_json
            bill_split_by_row_key[bill_split.source_row_key] = {
                "bill_split_id": bill_split.bill_draft_id,
                "payer_share_vnd": bill_split.payer_share_vnd,
                "receivable_vnd": bill_split.receivable_vnd,
            }
            bill_splits.append(
                {
                    "bill_split_id": bill_split.bill_draft_id,
                    "source_transaction_id": source.id,
                    "receivable_id": bill_split.receivable_id,
                    "total_vnd": bill_split.total_vnd,
                    "payer_share_vnd": bill_split.payer_share_vnd,
                    "receivable_vnd": bill_split.receivable_vnd,
                    **allocations,
                }
            )
        collection_by_row_key = {}
        for collection in collection_rows:
            origin = transaction_by_row_key[collection.paid_on_behalf_row_key]
            collected_transaction = transaction_by_row_key[collection.row_key]
            summary = receivable_summaries[collection.receivable_id]
            summary["collected_vnd"] += collection.amount_vnd
            summary["outstanding_vnd"] -= collection.amount_vnd
            summary["collections"].append(
                {
                    "transaction_id": collected_transaction.id,
                    "amount_vnd": collection.amount_vnd,
                }
            )
            collection_by_row_key[collection.row_key] = {
                "receivable_id": collection.receivable_id,
                "original_transaction_id": origin.id,
            }

        monthly: dict[str, dict[str, int]] = {}
        closing_balance_vnd = dataset.opening_balance_vnd
        transactions = []
        for row in rows:
            month = row.transaction_date.strftime("%Y-%m")
            if expanded:
                bucket = monthly.setdefault(
                    month,
                    {
                        "income_vnd": 0,
                        "expense_vnd": 0,
                        "cash_inflow_vnd": 0,
                        "cash_outflow_vnd": 0,
                        "net_cashflow_vnd": 0,
                    },
                )
                transaction_type = row.transaction_type
                if transaction_type is None:
                    raise HTTPException(status_code=503, detail="ledger transaction type is unavailable")
                signed_amount = cash_movement_vnd(row.direction, row.amount_vnd, transaction_type)
                if transaction_type != "internal_transfer":
                    bucket["net_cashflow_vnd"] += signed_amount
                    if row.direction == "income":
                        bucket["cash_inflow_vnd"] += row.amount_vnd
                    else:
                        bucket["cash_outflow_vnd"] += row.amount_vnd
                if transaction_type in {"salary_income", "freelance_income", "allowance_income"}:
                    bucket["income_vnd"] += row.amount_vnd
                elif row.row_key in bill_split_by_row_key:
                    bucket["expense_vnd"] += bill_split_by_row_key[row.row_key]["payer_share_vnd"]
                else:
                    bucket["expense_vnd"] += spending_vnd(
                        transaction_type, row.direction, row.amount_vnd
                    )
                account = account_by_row_key.get(row.row_key)
                if account is None:
                    raise HTTPException(status_code=503, detail="ledger account assignment is unavailable")
                account_summaries[account.id]["closing_balance_vnd"] += signed_amount
            else:
                bucket = monthly.setdefault(
                    month,
                    {"income_vnd": 0, "expense_vnd": 0, "net_cashflow_vnd": 0},
                )
                signed_amount = row.amount_vnd if row.direction == "income" else -row.amount_vnd
                if row.direction == "income":
                    bucket["income_vnd"] += row.amount_vnd
                else:
                    bucket["expense_vnd"] += row.amount_vnd
                bucket["net_cashflow_vnd"] += signed_amount
            closing_balance_vnd += signed_amount
            transaction = {
                "transaction_date": row.transaction_date.isoformat(),
                "direction": row.direction,
                "amount_vnd": row.amount_vnd,
                "category": row.category,
                "label": row.label,
            }
            if expanded:
                account = account_by_row_key[row.row_key]
                transaction.update(
                    {
                        "transaction_id": row.id,
                        "account_id": account.id,
                        "account_key": account.account_key,
                        "transaction_type": row.transaction_type,
                    }
                )
                transaction.update(transfer_by_row_key.get(row.row_key, {}))
                transaction.update(refund_origin_by_row_key.get(row.row_key, {}))
                if row.row_key in refund_ids_by_origin_row_key:
                    transaction["refund_transaction_ids"] = refund_ids_by_origin_row_key[
                        row.row_key
                    ]
                if row.row_key in receivable_by_origin_row_key:
                    transaction["receivable_id"] = receivable_by_origin_row_key[row.row_key]
                transaction.update(bill_split_by_row_key.get(row.row_key, {}))
                transaction.update(collection_by_row_key.get(row.row_key, {}))
            transactions.append(transaction)

        month_rows = []
        running_balance_vnd = dataset.opening_balance_vnd
        for month, values in sorted(monthly.items()):
            running_balance_vnd += values["net_cashflow_vnd"]
            month_rows.append({"month": month, **values, "closing_balance_vnd": running_balance_vnd})

        dataset_result = {
                "profile_id": dataset.profile_key,
                "basis": dataset.basis,
                "seed_version": dataset.seed_version,
                "history_start": dataset.history_start.isoformat(),
                "history_end": dataset.history_end.isoformat(),
                "as_of": dataset.as_of_date.isoformat(),
                "opening_balance_vnd": dataset.opening_balance_vnd,
                "seed_snapshot_id": dataset.snapshot_id,
                "seed_snapshot_balance_vnd": snapshot.balance_vnd,
                "transaction_count": dataset.transaction_count,
                "reconciles_to_seed_snapshot": closing_balance_vnd == snapshot.balance_vnd,
        }
        if expanded:
            dataset_result.update(
                {
                    "ledger_variant": "expanded",
                    "accounts_reconcile_to_seed_snapshot": sum(
                        int(account["closing_balance_vnd"])
                        for account in account_summaries.values()
                    )
                    == snapshot.balance_vnd,
                }
            )
        response = {
            "dataset": dataset_result,
            "monthly": month_rows,
            "transactions": transactions,
        }
        if expanded:
            response["transfers"] = transfers
            response["receivables"] = list(receivable_summaries.values())
            response["accounts"] = list(account_summaries.values())
            response["bill_splits"] = bill_splits
        return response

    @app.post("/bills/read-image")
    async def read_bill_image(
        request: Request,
        session: Annotated[Row, Depends(current_session)],
    ):
        """Return untrusted OCR suggestions without storing the image or changing the ledger."""
        if not os.environ.get("FINTWIN_DEEPSEEK_API_KEY", "").strip():
            raise HTTPException(status_code=503, detail="DeepSeek chưa được cấu hình.")
        if not bill_vision_limiter.allow(str(session.id)) or not llm_call_limiter.allow("global"):
            raise HTTPException(status_code=429, detail="Vui lòng thử lại sau.")
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > bill_vision.MAX_IMAGE_BYTES:
                raise HTTPException(status_code=413, detail="Ảnh tối đa 5 MB.")
        try:
            image, mime = await run_in_threadpool(bill_vision.normalize_image, bytes(data))
        except bill_vision.InvalidImage as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        try:
            return await run_in_threadpool(bill_vision.read_bill, image, mime)
        except bill_vision.VisionUnavailable as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/bills/drafts")
    def create_bill_split_draft(
        request: BillSplitDraftRequest,
        session: Annotated[Row, Depends(current_session)],
    ):
        """Preview ownership of an existing expanded-ledger expense.

        Structured IDs and integer amounts are the only accepted bill fields.
        The route does not parse text and does not write ledger cash movement.
        """
        with db() as connection:
            profile = _load_profile(connection, session.id)
        if (
            request.base_snapshot_id != profile["snapshot_id"]
            or request.base_version != profile["version"]
        ):
            raise HTTPException(
                status_code=409,
                detail="base snapshot/version is stale; refetch GET /profile and retry",
            )

        try:
            preview = build_bill_split_preview(
                participant_ids=[item.participant_id for item in request.participants],
                payer_participant_id=request.payer_participant_id,
                items=[item.model_dump() for item in request.items],
            )
        except BillSplitValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        total_vnd = int(preview["total_vnd"])
        with engine.begin() as connection:
            dataset = connection.execute(
                select(demo_datasets.c.id, demo_datasets.c.seed_version).where(
                    demo_datasets.c.session_id == session.id
                )
            ).first()
            if dataset is None:
                raise HTTPException(status_code=404, detail="ledger history is not available")
            if dataset.seed_version != EXPANDED_SEED_VERSION:
                raise HTTPException(
                    status_code=422,
                    detail="structured bill splitting requires an expanded ledger session",
                )
            source = connection.execute(
                select(
                    ledger_transactions.c.id,
                    ledger_transactions.c.row_key,
                    ledger_transactions.c.transaction_date,
                    ledger_transactions.c.direction,
                    ledger_transactions.c.amount_vnd,
                    ledger_transactions.c.category,
                    canonical_transaction_type_expression().label("transaction_type"),
                )
                .select_from(
                    ledger_transactions.outerjoin(
                        ledger_transaction_semantics,
                        ledger_transaction_semantics.c.transaction_id == ledger_transactions.c.id,
                    ).outerjoin(
                        ledger_extended_transaction_semantics,
                        ledger_extended_transaction_semantics.c.transaction_id
                        == ledger_transactions.c.id,
                    )
                )
                .where(
                    ledger_transactions.c.id == request.source_transaction_id,
                    ledger_transactions.c.session_id == session.id,
                    ledger_transactions.c.dataset_id == dataset.id,
                )
            ).first()
            if source is None:
                raise HTTPException(status_code=404, detail="source transaction not found")
            if source.direction != "expense" or source.transaction_type != "expense":
                raise HTTPException(
                    status_code=422,
                    detail="source_transaction_id must refer to an ordinary expense movement",
                )
            if source.amount_vnd != total_vnd:
                raise HTTPException(
                    status_code=422,
                    detail="bill item total must equal the source expense amount",
                )
            account_assignment = connection.execute(
                select(ledger_transaction_accounts.c.account_id).where(
                    ledger_transaction_accounts.c.session_id == session.id,
                    ledger_transaction_accounts.c.dataset_id == dataset.id,
                    ledger_transaction_accounts.c.row_key == source.row_key,
                )
            ).first()
            if account_assignment is None:
                raise HTTPException(
                    status_code=422,
                    detail="source transaction has no expanded-ledger account assignment",
                )
            existing_receivable = connection.execute(
                select(ledger_receivables.c.id).where(
                    ledger_receivables.c.session_id == session.id,
                    ledger_receivables.c.dataset_id == dataset.id,
                    ledger_receivables.c.paid_on_behalf_row_key == source.row_key,
                )
            ).first()
            if existing_receivable is not None:
                raise HTTPException(
                    status_code=409,
                    detail="source transaction already has a receivable",
                )

            draft_id = str(uuid4())
            preview.update(
                {
                    "source_transaction_id": source.id,
                    "source_transaction_date": source.transaction_date.isoformat(),
                    "source_category": source.category,
                }
            )
            now = datetime.now(UTC)
            connection.execute(
                bill_split_drafts.insert().values(
                    id=draft_id,
                    session_id=session.id,
                    dataset_id=dataset.id,
                    source_row_key=source.row_key,
                    base_snapshot_id=profile["snapshot_id"],
                    base_version=profile["version"],
                    result_json=preview,
                    status="pending",
                    created_at=now,
                    expires_at=now + BILL_DRAFT_TTL,
                )
            )
        return {
            "bill_draft_id": draft_id,
            "status": "pending",
            "base_snapshot_id": profile["snapshot_id"],
            "base_version": profile["version"],
            "preview": preview,
        }

    @app.post("/bills/drafts/{bill_draft_id}/confirm")
    def confirm_bill_split_route(
        bill_draft_id: str,
        session: Annotated[Row, Depends(current_session)],
        idempotency_key: str | None = Header(default=None),
    ):
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(status_code=400, detail="Idempotency-Key required (max 128 chars)")
        try:
            with engine.begin() as connection:
                receipt = confirm_bill_split(
                    connection,
                    session_id=session.id,
                    bill_draft_id=bill_draft_id,
                    idempotency_key=idempotency_key,
                    request_id=str(uuid4()),
                )
        except BillSplitNotFound as exc:
            _record_audit(
                "bill_split.confirm_rejected",
                session.id,
                object_id=bill_draft_id,
                metadata={"reason": "bill_draft_not_found"},
            )
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except BillSplitNotPending as exc:
            _record_audit(
                "bill_split.confirm_rejected",
                session.id,
                object_id=bill_draft_id,
                metadata={"reason": "bill_draft_not_pending"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except BillSplitStale as exc:
            _record_audit(
                "bill_split.confirm_rejected",
                session.id,
                object_id=bill_draft_id,
                metadata={"reason": "stale_snapshot"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except BillSplitIdempotencyConflict as exc:
            _record_audit(
                "bill_split.confirm_rejected",
                session.id,
                object_id=bill_draft_id,
                metadata={"reason": "idempotency_key_conflict"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except BillSplitSourceConflict as exc:
            _record_audit(
                "bill_split.confirm_rejected",
                session.id,
                object_id=bill_draft_id,
                metadata={"reason": "source_conflict"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return asdict(receipt)

    @app.get("/profile")
    def get_profile(session: Annotated[Row, Depends(current_session)]):
        with db() as connection:
            return _load_profile(connection, session.id)

    @app.get("/profile/context")
    def get_profile_context(session: Annotated[Row, Depends(current_session)]):
        """Household, debts, assets, protection and plans plus a server-derived assessment."""
        with db() as connection:
            profile = _load_profile(connection, session.id)
            context = build_profile_context(connection, session.id, profile)
        if context is None:
            raise HTTPException(status_code=404, detail="profile context is not available for this session")
        return context

    @app.post("/profile/context/drafts")
    def create_profile_context_draft(
        request: ProfileContextDraftRequest, session: Annotated[Row, Depends(current_session)]
    ):
        """Preview replacing whole sections of the profile context; nothing is saved until confirmed."""
        with db() as connection:
            profile = _load_profile(connection, session.id)
            if (
                request.base_snapshot_id != profile["snapshot_id"]
                or request.base_version != profile["version"]
            ):
                raise HTTPException(
                    status_code=409,
                    detail="base snapshot/version is stale; refetch GET /profile and retry",
                )
            try:
                request.check_dates(date.fromisoformat(profile["as_of"]))
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            sections = normalize(request)
            before = build_profile_context(connection, session.id, profile)
            if before is None:
                raise HTTPException(
                    status_code=404, detail="profile context is not available for this session"
                )
            after = build_profile_context(connection, session.id, profile, overrides=sections)
        preview = {
            "sections": sections,
            "assessment_before": before["assessment"],
            "assessment_after": after["assessment"],
        }
        draft_id = str(uuid4())
        now = datetime.now(UTC)
        with engine.begin() as connection:
            connection.execute(
                profile_context_drafts.insert().values(
                    id=draft_id,
                    session_id=session.id,
                    base_snapshot_id=request.base_snapshot_id,
                    base_version=request.base_version,
                    result_json={"sections": sections},
                    status="pending",
                    created_at=now,
                    expires_at=now + PROFILE_DRAFT_TTL,
                )
            )
        return {
            "draft_id": draft_id,
            "status": "pending",
            "base_snapshot_id": request.base_snapshot_id,
            "base_version": request.base_version,
            "expires_at": (now + PROFILE_DRAFT_TTL).isoformat(),
            "sections_replaced": list(request.sections()),
            "preview": preview,
        }

    @app.post("/profile/context/drafts/{draft_id}/confirm")
    def confirm_profile_context_route(
        draft_id: str,
        session: Annotated[Row, Depends(current_session)],
        idempotency_key: str | None = Header(default=None),
    ):
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(status_code=400, detail="Idempotency-Key required (max 128 chars)")
        reasons = (
            (DraftNotFound, 404, "draft_not_found"),
            (DraftNotPending, 409, "draft_not_pending"),
            (StaleSnapshot, 409, "stale_snapshot"),
            (IdempotencyKeyConflict, 409, "idempotency_key_conflict"),
        )
        try:
            with engine.begin() as connection:
                receipt = confirm_profile_context(
                    connection,
                    session_id=session.id,
                    draft_id=draft_id,
                    idempotency_key=idempotency_key,
                    request_id=str(uuid4()),
                )
        except tuple(error for error, _, _ in reasons) as exc:
            status_code, reason = next((code, why) for error, code, why in reasons if isinstance(exc, error))
            _record_audit(
                "profile_context.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": reason},
            )
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        return {
            "draft_id": receipt.draft_id,
            "status": receipt.status,
            "version": receipt.version,
            "sections_replaced": receipt.sections_replaced,
            "committed_at": receipt.committed_at,
        }

    @app.post("/tools/safe-to-spend")
    def safe_spend(request: SafeSpendRequest, session: Annotated[Row, Depends(current_session)]):
        with db() as connection:
            profile = _load_profile(connection, session.id)
        try:
            return safe_to_spend(_finance_snapshot(profile), request.horizon_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/tools/financial-summary")
    def financial_summary(
        request: FinancialSummaryRequest, session: Annotated[Row, Depends(current_session)]
    ):
        with db() as connection:
            profile = _load_profile(connection, session.id)
        try:
            result = safe_to_spend(_finance_snapshot(profile), request.horizon_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "snapshot_id": result["snapshot_id"],
            "as_of": profile["as_of"],
            "balance_vnd": profile["balance_vnd"],
            "reserve_vnd": result["reserve_vnd"],
            "available_vnd": result["available_vnd"],
            "shortfall_vnd": result["shortfall_vnd"],
            "minimum_balance_vnd": result["minimum_balance_vnd"],
            "series": result["series"],
        }

    _INVALID_PURCHASE_REASONS = {
        "horizon precedes purchase": "ngày tính đến đang trước ngày mua",
        "horizon precedes snapshot": "ngày tính đến đang trước ngày hồ sơ",
        "invalid amount or purchase date": "số tiền hoặc ngày mua chưa hợp lệ (ngày mua cần từ ngày hồ sơ trở đi)",
        "first_due_date must be on or after purchase": "kỳ trả góp đầu tiên đang trước ngày mua",
        "term_months must be 1..60": "số tháng trả góp cần từ 1 đến 60",
        "installment fees must be known and nonnegative": "phí trả góp chưa hợp lệ",
    }

    def _simulate_for_turn(
        purchase_data: dict[str, Any], session: Row
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Run the purchase simulation for a chat turn.

        Inputs that fail the route's own validation become a spoken reason the
        gateway asks about, instead of surfacing as an HTTP 422 to the chat.
        """
        try:
            request = PurchaseRequest(**purchase_data)
        except ValidationError:
            return None, "số tiền hoặc các ngày nằm ngoài phạm vi cho phép"
        try:
            return simulate(request, session), None
        except HTTPException as exc:
            if exc.status_code != 422:
                raise
            return None, _INVALID_PURCHASE_REASONS.get(str(exc.detail), "dữ kiện mua hàng chưa nhất quán")

    @app.post("/tools/simulate-purchase")
    def simulate(request: PurchaseRequest, session: Annotated[Row, Depends(current_session)]):
        with db() as connection:
            profile = _load_profile(connection, session.id)
        result = _simulate(_finance_snapshot(profile), request)
        # B05.3: persist every simulation as a `scenarios` row so a later turn
        # can reference "that scenario" by id (e.g. via /tools/compare-options)
        # instead of re-sending every parameter. Only ever reached after
        # `_simulate` has validated the request -- an invalid request (e.g. a
        # missing installment fee) 422s above and nothing is stored.
        assumptions = request.model_dump(mode="json")
        with engine.begin() as connection:
            scenario = create_scenario(
                connection,
                session_id=session.id,
                snapshot_id=profile["snapshot_id"],
                base_version=profile["version"],
                kind="purchase",
                assumptions=assumptions,
                result=result,
            )
        return {
            "scenario_id": scenario.scenario_id,
            "snapshot_id": scenario.snapshot_id,
            "assumptions": scenario.assumptions,
            "result": scenario.result,
            "created_at": scenario.created_at,
        }

    @app.post("/tools/compare-options")
    def compare_options(
        request: CompareOptionsRequest, session: Annotated[Row, Depends(current_session)]
    ):
        try:
            with db() as connection:
                records = get_scenarios_for_comparison(
                    connection,
                    session_id=session.id,
                    scenario_ids=request.scenario_ids,
                    horizon_date=request.horizon_date.isoformat(),
                )
        except ScenarioNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ScenarioMismatch as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "snapshot_id": records[0].snapshot_id,
            "horizon_date": request.horizon_date.isoformat(),
            "options": [
                {
                    "scenario_id": record.scenario_id,
                    "assumptions": record.assumptions,
                    "result": record.result,
                    "created_at": record.created_at,
                }
                for record in records
            ],
            "assumptions_note": (
                "Compares scenarios already simulated and stored for this "
                "session, snapshot and horizon; no compound interest, "
                "prepayment, or loan-contract modeling (see "
                "docs/api-contract.md)."
            ),
        }

    @app.post("/tools/optimize-goals")
    def optimize_goals_route(
        request: OptimizeGoalsRequest, session: Annotated[Row, Depends(current_session)]
    ):
        with db() as connection:
            profile = _load_profile(connection, session.id)
            # IL04/L5.2: preference is derived only from this session's
            # confirmed plan history. `fetch_draft_history()` requires the
            # committed draft, matching plan and matching idempotency
            # receipt, and reuses the same connection `_load_profile` just
            # used. Cold start returns an empty hint, which follows the
            # optimizer's unchanged no-hint path.
            history = fetch_draft_history(connection, session_id=session.id)
            snapshot = _finance_snapshot(profile)
            # L6.1b route wiring: only runs when the caller opts in with
            # `forecast_month_start`. Omitted (the default) -- this whole
            # block is skipped and `forecast_risk` stays `None`, so
            # `optimize_goals()` below is called exactly as it was before
            # this field existed (see `test_optimize_goals_route_matches_
            # direct_call_with_no_hint_for_fresh_session`, which this slice
            # extends rather than changes).
            monthly_forecast = None
            if request.forecast_month_start is not None:
                try:
                    eligible_month_start, monthly_forecast = _build_monthly_forecast(
                        connection, session.id, snapshot
                    )
                except LedgerDatasetNotFoundError as exc:
                    raise HTTPException(status_code=404, detail=str(exc)) from exc
                except InsufficientLedgerHistoryError as exc:
                    # Decision (Backend/data, recorded in
                    # docs/api-contract.md's L6.1b section): 422, not a
                    # silent skip-the-gate. `forecast_month_start` is an
                    # explicit request to risk-check a month; if the ledger
                    # cannot produce a baseline to check it against, the
                    # route must say so rather than quietly returning a
                    # `feasible` result that was never actually risk-checked
                    # (AGENTS.md: never let a result claim more than was
                    # verified).
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                except LedgerForecastError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                if request.forecast_month_start != eligible_month_start:
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            "forecast_month_start must equal the nearest eligible "
                            f"future month ({eligible_month_start.isoformat()}); "
                            "compare_monthly_forecast_risk() only accepts a month "
                            "strictly after the session's as_of date."
                        ),
                    )
        preference = compute_priority_preference(history)
        preference_payload = asdict(preference)
        priority_hint = preference.priority_hint
        goal_specs = [
            GoalSpec(
                goal_id=g["id"],
                name=g["name"],
                target_vnd=g["target_vnd"],
                funded_vnd=g["funded_vnd"],
                deadline=date.fromisoformat(g["deadline"]),
                priority=g["priority"],
                hard_deadline=g["hard_deadline"],
            )
            for g in profile["goals"]
        ]
        forecast_risk_comparison = None
        try:
            if monthly_forecast is not None:
                forecast_risk_comparison = compare_monthly_forecast_risk(
                    snapshot, monthly_forecast, request.horizon_date
                )
            result = optimize_goals(
                snapshot, goal_specs, request.horizon_date, priority_hint, forecast_risk_comparison
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # B06.3: persisted as a `kind='optimization'` scenario (the
        # `scenarios` table's CHECK constraint already allows this kind,
        # see db_schema.py) using the *same* assumptions key name
        # (`horizon_date`) /tools/simulate-purchase stores, so
        # `/tools/compare-options`'s existing same-session/snapshot/horizon
        # matching needs no changes to compare an optimization against a
        # purchase scenario.
        assumptions = {
            "horizon_date": request.horizon_date.isoformat(),
            "goal_ids": [g.goal_id for g in goal_specs],
            # Safe derived metadata only: no transcript, free text, amounts
            # outside the existing optimizer result, or personal profile
            # fields are copied into this provenance object.
            "preference": preference_payload,
        }
        if request.forecast_month_start is not None:
            assumptions["forecast_month_start"] = request.forecast_month_start.isoformat()
        with engine.begin() as connection:
            scenario = create_scenario(
                connection,
                session_id=session.id,
                snapshot_id=profile["snapshot_id"],
                base_version=profile["version"],
                kind="optimization",
                assumptions=assumptions,
                result=result,
            )
        return {
            "scenario_id": scenario.scenario_id,
            "snapshot_id": scenario.snapshot_id,
            "assumptions": scenario.assumptions,
            "result": scenario.result,
            "preference": preference_payload,
            "created_at": scenario.created_at,
        }

    @app.get("/tools/semantic-catalog")
    def semantic_catalog_route(_session: Annotated[Row, Depends(current_session)]):
        return semantic_catalog()

    @app.post("/tools/semantic-query")
    def semantic_query_route(
        body: SemanticQueryRequest, session: Annotated[Row, Depends(current_session)]
    ):
        try:
            with db() as connection:
                return execute_semantic_query(connection, session.id, body.snapshot_id, body.query)
        except StaleReadSnapshot as exc:
            raise HTTPException(status_code=409, detail="snapshot_id is stale") from exc
        except (LedgerDatasetNotFound, LedgerDatasetNotFoundError) as exc:
            raise HTTPException(status_code=404, detail="Phiên này chưa có ledger.") from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail="Không truy vấn được kỳ hoặc bộ lọc này trong dữ liệu demo của phiên.",
            ) from exc

    def _semantic_ask(
        question: str,
        snapshot_id: str,
        session: Row,
        profile: dict[str, Any],
        *,
        count_only: bool = False,
    ):
        if snapshot_id != profile["snapshot_id"]:
            raise HTTPException(status_code=409, detail="snapshot_id is stale")
        if not 1 <= len(question) <= 500:
            raise HTTPException(status_code=422, detail="Hãy nhập câu tra cứu từ 1 đến 500 ký tự.")
        try:
            query = plan_semantic_question(question, as_of=date.fromisoformat(profile["as_of"]))
        except SemanticPlannerUnavailable as exc:
            raise HTTPException(status_code=503, detail="DeepSeek chưa phản hồi được.") from exc
        if query is None:
            if not semantic_planner_configured():
                raise HTTPException(status_code=503, detail="Cần bật DeepSeek để tra cứu qua chat.")
            raise HTTPException(status_code=422, detail="Chưa có truy vấn phù hợp cho câu hỏi này.")
        if count_only and query.operation != "count":
            raise HTTPException(status_code=422, detail="Chưa có truy vấn đếm phù hợp cho câu hỏi này.")
        result = semantic_query_route(SemanticQueryRequest(snapshot_id=snapshot_id, query=query), session)
        return {"query": query.model_dump(mode="json", exclude_none=True), "result": result}

    @app.post("/tools/semantic-ask")
    def semantic_ask_route(body: SemanticAskRequest, session: Annotated[Row, Depends(current_session)]):
        if not agent_turn_limiter.allow(session.id):
            raise HTTPException(status_code=429, detail="too many agent turns; slow down")
        with db() as connection:
            profile = _load_profile(connection, session.id)
        return _semantic_ask(body.question, body.snapshot_id, session, profile)

    @app.post("/tools/query-metric")
    def query_metric_route(
        request: QueryMetricRequest, session: Annotated[Row, Depends(current_session)]
    ):
        """IL01 wiring (v0.3). Read-only -- `db()`/`engine.connect()` only,
        never `engine.begin()`, never a `repository.py` write function.
        `metric`/`filters`/`period`/`compare`/`group_by` are forwarded to
        `semantic.registry.query_metric()`, which owns every domain
        validation (unknown metric, filter not allowed for this metric,
        unknown category, malformed period/compare) and raises a
        `SemanticLayerError` (a `ValueError` subclass) for any of them --
        mapped to 422 here exactly like every other tool route maps a
        `ValueError` from `finance.py`/`optimizer.py`. `session_id` comes
        only from the authenticated session, never the request body. This
        is not a tool-confirm route: the result is display/explanation
        input only and is never committed anywhere.
        """
        try:
            with db() as connection:
                result = query_metric(
                    connection,
                    session.id,
                    request.metric,
                    request.filters,
                    request.period,
                    request.compare,
                    source=request.source,
                    metric_version=request.metric_version,
                    group_by=request.group_by,
                )
        except LedgerDatasetNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SemanticLayerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        response = {
            "session_id": result.session_id,
            "snapshot_id": result.snapshot_id,
            "metric": result.metric,
            "metric_version": result.metric_version,
            "value": result.value,
            "unit": result.unit,
            "period": result.period,
            "period_start": result.period_start,
            "period_end": result.period_end,
            "filters": result.filters,
            "compare_period": result.compare_period,
            "compare_value": result.compare_value,
            "delta": result.delta,
            "source": result.source,
            "basis": result.basis,
            "seed_version": result.seed_version,
        }
        if result.history_scope is not None:
            response["history_scope"] = result.history_scope
        if result.group_by is not None:
            response["group_by"] = result.group_by
            response["groups"] = [
                {"key": group.key, "value": group.value} for group in result.groups or ()
            ]
        return response

    @app.post("/tools/forecast-cashflow")
    def forecast_cashflow_route(
        request: ForecastCashflowRequest, session: Annotated[Row, Depends(current_session)]
    ):
        """IL02 wiring (v0.3). Read-only -- `db()`/`engine.connect()` only,
        no scenario/plan row written. Unlike `/tools/simulate-purchase`,
        this result is not persisted for later reference by id: neither
        IL02's own file list nor the v0.3 contract propose a stored
        reference for a forecast, so none is added here. `session_id`
        comes only from the authenticated session. Not a tool-confirm
        route: display/explanation input only, never committed.
        """
        with db() as connection:
            profile = _load_profile(connection, session.id)
        try:
            result = forecast_cashflow(_finance_snapshot(profile), request.horizon_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "snapshot_id": result.snapshot_id,
            "as_of": result.as_of.isoformat(),
            "horizon_date": result.horizon_date.isoformat(),
            "basis": result.basis,
            "series": [
                {
                    "date": point.date.isoformat(),
                    "median_vnd": point.median_vnd,
                    "p10_vnd": point.p10_vnd,
                    "p90_vnd": point.p90_vnd,
                }
                for point in result.series
            ],
        }

    @app.post("/tools/forecast-ledger")
    def forecast_ledger_route(session: Annotated[Row, Depends(current_session)]):
        """Read-only monthly synthetic baseline from this bearer session's ledger."""
        try:
            with db() as connection:
                result = forecast_ledger(connection, session.id)
        except LedgerDatasetNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InsufficientLedgerHistoryError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return asdict(result)

    @app.post("/profile/drafts")
    def create_profile_draft(
        request: ProfileDraftRequest, session: Annotated[Row, Depends(current_session)]
    ):
        with db() as connection:
            profile = _load_profile(connection, session.id)
        if (
            request.base_snapshot_id != profile["snapshot_id"]
            or request.base_version != profile["version"]
        ):
            raise HTTPException(
                status_code=409,
                detail="base snapshot/version is stale; refetch GET /profile and retry",
            )
        preview = {
            "as_of": request.as_of.isoformat(),
            "balance_vnd": request.balance_vnd,
            "reserve_vnd": request.reserve_vnd,
            "items": [item.model_dump(mode="json") for item in request.items],
            "goals": [goal.model_dump(mode="json") for goal in request.goals],
        }
        draft_id = str(uuid4())
        now = datetime.now(UTC)
        with engine.begin() as connection:
            connection.execute(
                drafts.insert().values(
                    id=draft_id,
                    session_id=session.id,
                    base_snapshot_id=request.base_snapshot_id,
                    base_version=request.base_version,
                    kind="profile",
                    result_json=preview,
                    status="pending",
                    created_at=now,
                    expires_at=now + PROFILE_DRAFT_TTL,
                )
            )
        return {
            "draft_id": draft_id,
            "status": "pending",
            "base_snapshot_id": request.base_snapshot_id,
            "base_version": request.base_version,
            "preview": preview,
        }

    @app.post("/profile/drafts/{draft_id}/confirm")
    def confirm_profile_draft_route(
        draft_id: str,
        session: Annotated[Row, Depends(current_session)],
        idempotency_key: str | None = Header(default=None),
    ):
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(status_code=400, detail="Idempotency-Key required (max 128 chars)")
        try:
            with engine.begin() as connection:
                receipt = confirm_profile_draft(
                    connection,
                    session_id=session.id,
                    draft_id=draft_id,
                    idempotency_key=idempotency_key,
                    request_id=str(uuid4()),
                )
        except DraftNotFound as exc:
            _record_audit(
                "profile.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "draft_not_found"},
            )
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DraftNotPending as exc:
            _record_audit(
                "profile.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "draft_not_pending"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except StaleSnapshot as exc:
            _record_audit(
                "profile.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "stale_snapshot"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except IdempotencyKeyConflict as exc:
            _record_audit(
                "profile.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "idempotency_key_conflict"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "draft_id": receipt.draft_id,
            "status": receipt.status,
            "version": receipt.version,
            "profile_snapshot_id": receipt.profile_snapshot_id,
            "committed_at": receipt.committed_at,
        }

    @app.post("/plans/drafts")
    def create_plan_draft(
        request: PlanDraftRequest, session: Annotated[Row, Depends(current_session)]
    ):
        """B07.1: recompute from the *current* snapshot/scenario, pin
        `base_version`, store as pending, return a preview. The request
        never carries a money field -- only `scenario_id` (an already
        validated/stored `/tools/simulate-purchase` or
        `/tools/optimize-goals` result) plus `base_snapshot_id`/
        `base_version` -- so there is nothing here for an untrusted caller
        to tamper with; the preview is always re-derived server-side from
        the stored scenario, never from client-resent amounts. This route
        only ever creates a draft -- confirming one is a separate route
        that requires an explicit `Idempotency-Key` from an explicit UI
        confirm tap, never reachable from a model tool call alone.
        """
        with db() as connection:
            profile = _load_profile(connection, session.id)
        if (
            request.base_snapshot_id != profile["snapshot_id"]
            or request.base_version != profile["version"]
        ):
            _record_audit(
                "plan.draft_rejected", session.id, metadata={"reason": "stale_snapshot"}
            )
            raise HTTPException(
                status_code=409,
                detail="base snapshot/version is stale; refetch GET /profile and retry",
            )
        try:
            with db() as connection:
                scenario = get_scenario(
                    connection, session_id=session.id, scenario_id=request.scenario_id
                )
                planning_workflow = get_agent_workflow(
                    connection, session_id=session.id
                )
        except ScenarioNotFound as exc:
            _record_audit(
                "plan.draft_rejected",
                session.id,
                object_id=request.scenario_id,
                metadata={"reason": "scenario_not_found"},
            )
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if scenario.snapshot_id != profile["snapshot_id"]:
            _record_audit(
                "plan.draft_rejected",
                session.id,
                object_id=scenario.scenario_id,
                metadata={"reason": "scenario_snapshot_mismatch"},
            )
            raise HTTPException(
                status_code=409,
                detail="scenario was computed against a different snapshot; recreate it",
            )
        if scenario.base_version != profile["version"]:
            _record_audit(
                "plan.draft_rejected",
                session.id,
                object_id=scenario.scenario_id,
                metadata={"scenario_id": scenario.scenario_id, "reason": "stale_session_version"},
            )
            raise HTTPException(
                status_code=409,
                detail="scenario was computed against an older session version; recreate it",
            )

        # Planning scenarios are current only for the exact workflow revision
        # and option that produced them. This makes an older option unusable
        # after a user changes the goal or horizon, while keeping unrelated
        # purchase and direct optimizer scenarios on their existing path.
        workflow_id = scenario.assumptions.get("workflow_id")
        if workflow_id is not None:
            source_revision = scenario.assumptions.get("workflow_revision")
            source_option = scenario.assumptions.get("workflow_option")
            current_state = planning_workflow.state if planning_workflow is not None else {}
            current_option = (
                planning_workflow is not None
                and planning_workflow.workflow_id == workflow_id
                and planning_workflow.snapshot_id == request.base_snapshot_id
                and planning_workflow.base_version == request.base_version
                and isinstance(source_revision, int)
                and not isinstance(source_revision, bool)
                and isinstance(source_option, int)
                and not isinstance(source_option, bool)
                and 1 <= source_option <= len(current_state.get("scenario_ids", []))
                and current_state["scenario_ids"][source_option - 1] == scenario.scenario_id
            )
            current_comparison = (
                current_option
                and planning_workflow.status == "comparison_ready"
                and planning_workflow.revision == source_revision
            )
            reserved_draft = (
                current_option
                and planning_workflow.status == "awaiting_confirmation"
                and planning_workflow.revision == source_revision + 1
                and current_state.get("draft_in_progress") is True
                and current_state.get("draft_id") is None
                and current_state.get("draft_source_scenario_id") == scenario.scenario_id
                and current_state.get("draft_source_revision") == source_revision
            )
            if not (current_comparison or reserved_draft):
                _record_audit(
                    "plan.draft_rejected",
                    session.id,
                    object_id=scenario.scenario_id,
                    metadata={"scenario_id": scenario.scenario_id, "reason": "stale_workflow_option"},
                )
                raise HTTPException(
                    status_code=409,
                    detail="planning option is stale; recompute the current comparison",
                )

        draft_result = scenario.result
        if scenario.kind == "optimization":
            def reject_optimization_draft(
                reason: str, status_code: int, detail: str
            ) -> NoReturn:
                _record_audit(
                    "plan.draft_rejected",
                    session.id,
                    object_id=scenario.scenario_id,
                    metadata={
                        "scenario_id": scenario.scenario_id,
                        "scenario_kind": scenario.kind,
                        "reason": reason,
                    },
                )
                raise HTTPException(status_code=status_code, detail=detail)

            assumptions = scenario.assumptions
            stored_result = scenario.result
            if not isinstance(assumptions, dict) or not isinstance(stored_result, dict):
                reject_optimization_draft(
                    "scenario_mismatch", 409, "optimization scenario is malformed"
                )

            horizon_raw = assumptions.get("horizon_date")
            try:
                if not isinstance(horizon_raw, str):
                    raise TypeError("horizon_date is missing")
                horizon_date = date.fromisoformat(horizon_raw)
                if horizon_date.isoformat() != horizon_raw:
                    raise ValueError("horizon_date is not canonical")
            except (TypeError, ValueError) as exc:
                reject_optimization_draft(
                    "scenario_mismatch", 409, f"optimization scenario has invalid horizon: {exc}"
                )
            snapshot = _finance_snapshot(profile)
            goal_specs = [
                GoalSpec(
                    goal_id=goal["id"],
                    name=goal["name"],
                    target_vnd=goal["target_vnd"],
                    funded_vnd=goal["funded_vnd"],
                    deadline=date.fromisoformat(goal["deadline"]),
                    priority=goal["priority"],
                    hard_deadline=goal["hard_deadline"],
                )
                for goal in profile["goals"]
            ]
            goal_ids = [goal.goal_id for goal in goal_specs]
            if (
                assumptions.get("goal_ids") != goal_ids
                or stored_result.get("snapshot_id") != scenario.snapshot_id
                or stored_result.get("horizon_date") != horizon_raw
                or stored_result.get("feasible") is not True
                or type(stored_result.get("reserve_vnd")) is not int
                or stored_result.get("reserve_vnd") != snapshot.reserve_vnd
                or type(stored_result.get("minimum_balance_vnd")) is not int
                or stored_result.get("minimum_balance_vnd") < snapshot.reserve_vnd
            ):
                reject_optimization_draft(
                    "scenario_mismatch",
                    409,
                    "optimization scenario does not match the current snapshot and goals",
                )

            allocation = stored_result.get("allocation")
            if not isinstance(allocation, dict) or set(allocation) != set(goal_ids):
                reject_optimization_draft(
                    "invalid_allocation",
                    409,
                    "optimization allocation is missing or has unexpected goal ids",
                )
            for goal in goal_specs:
                amount = allocation[goal.goal_id]
                if (
                    type(amount) is not int
                    or amount < 0
                    or amount > goal.shortfall_vnd
                    or goal.deadline < snapshot.as_of
                    or goal.deadline > horizon_date
                ):
                    reject_optimization_draft(
                        "invalid_allocation",
                        409,
                        "optimization allocation is not a valid integer VND allocation",
                    )

            try:
                with db() as connection:
                    eligible_month_start, forecast = _build_monthly_forecast(
                        connection, session.id, snapshot
                    )
            except LedgerForecastError as exc:
                reject_optimization_draft(
                    "forecast_unavailable",
                    422,
                    f"forecast risk check is unavailable: {exc}",
                )

            for stored_month in (
                assumptions.get("forecast_month_start"),
                stored_result.get("forecast_month_start"),
            ):
                if stored_month is not None:
                    try:
                        parsed_month = date.fromisoformat(stored_month)
                    except (TypeError, ValueError):
                        reject_optimization_draft(
                            "scenario_mismatch",
                            409,
                            "optimization scenario has an invalid forecast month",
                        )
                    if parsed_month.isoformat() != stored_month or parsed_month != eligible_month_start:
                        reject_optimization_draft(
                            "scenario_mismatch",
                            409,
                            "optimization scenario forecast month does not match the current snapshot",
                        )
            try:
                forecast_risk = compare_monthly_forecast_risk(
                    snapshot, forecast, horizon_date
                )
                stress_snapshot = forecast_stress_snapshot(
                    snapshot, forecast, horizon_date
                )
            except ForecastMonthIneligibleError as exc:
                reject_optimization_draft(
                    "forecast_horizon_ineligible",
                    422,
                    f"forecast risk check cannot cover the full eligible month: {exc}",
                )
            except ForecastRiskError as exc:
                reject_optimization_draft(
                    "forecast_mismatch", 409, f"forecast risk check did not match: {exc}"
                )

            if (
                forecast_risk.snapshot_id != snapshot.id
                or forecast_risk.horizon_date != horizon_date
                or forecast_risk.stress.shortfall_vnd > 0
            ):
                reject_optimization_draft(
                    "forecast_stress_breach",
                    409,
                    "optimization scenario fails the current forecast reserve stress check",
                )

            # Re-check both the planned path and the forecast stress path
            # using the exact integer allocation stored in the scenario.
            # This is deliberately a validation only: the draft route never
            # changes or rounds the optimizer's published allocation.
            allocation_items = tuple(
                CashItem(
                    goal.deadline,
                    -allocation[goal.goal_id],
                    f"goal allocation {goal.goal_id}",
                )
                for goal in goal_specs
                if allocation[goal.goal_id] > 0
            )
            planned_with_allocation = replace(
                snapshot, items=snapshot.items + allocation_items
            )
            stress_with_allocation = replace(
                stress_snapshot, items=stress_snapshot.items + allocation_items
            )
            if (
                safe_to_spend(planned_with_allocation, horizon_date)["shortfall_vnd"] > 0
                or safe_to_spend(stress_with_allocation, horizon_date)["shortfall_vnd"] > 0
            ):
                reject_optimization_draft(
                    "allocation_unsafe",
                    409,
                    "optimization allocation would breach the reserve floor",
                )

            draft_result = dict(stored_result)
            draft_result.update(
                {
                    "baseline_feasible": True,
                    "forecast_risk_checked": True,
                    "forecast_stress_breach": False,
                    # This route's shared forecast builder currently emits
                    # only the synthetic ledger baseline; it is not calibrated.
                    "forecast_basis_calibrated": False,
                    "forecast_risk_source": forecast_risk.source,
                    "forecast_risk_basis": forecast_risk.basis,
                    "forecast_risk_seed_version": forecast_risk.seed_version,
                    "forecast_risk_cutoff_date": (
                        forecast_risk.cutoff_date.isoformat()
                        if forecast_risk.cutoff_date is not None
                        else None
                    ),
                    "forecast_month_start": forecast_risk.forecast_month_start.isoformat(),
                }
            )

        preview = {
            "scenario_id": scenario.scenario_id,
            "scenario_kind": scenario.kind,
            "assumptions": scenario.assumptions,
            "result": draft_result,
            "note": request.note,
        }
        draft_id = str(uuid4())
        now = datetime.now(UTC)
        stale_during_check = False
        with engine.begin() as connection:
            current_session_state = connection.execute(
                select(sessions.c.version, sessions.c.current_snapshot_id)
                .where(sessions.c.id == session.id)
                .with_for_update()
            ).first()
            if (
                current_session_state is None
                or current_session_state.version != request.base_version
                or current_session_state.current_snapshot_id != request.base_snapshot_id
            ):
                stale_during_check = True
            else:
                connection.execute(
                    drafts.insert().values(
                        id=draft_id,
                        session_id=session.id,
                        base_snapshot_id=request.base_snapshot_id,
                        base_version=request.base_version,
                        kind="plan",
                        result_json=draft_result,
                        status="pending",
                        created_at=now,
                        expires_at=now + PLAN_DRAFT_TTL,
                    )
                )
                write_audit_event(
                    connection,
                    session_id=session.id,
                    event_type="plan.draft_created",
                    request_id=str(uuid4()),
                    object_id=draft_id,
                    metadata={"scenario_id": scenario.scenario_id, "scenario_kind": scenario.kind},
                )
        if stale_during_check:
            _record_audit(
                "plan.draft_rejected",
                session.id,
                object_id=scenario.scenario_id,
                metadata={"reason": "stale_snapshot"},
            )
            raise HTTPException(
                status_code=409,
                detail="base snapshot/version changed during draft validation; refetch GET /profile and retry",
            )
        return {
            "draft_id": draft_id,
            "status": "pending",
            "base_snapshot_id": request.base_snapshot_id,
            "base_version": request.base_version,
            "preview": preview,
        }

    @app.post("/plans/{plan_id}/restore-drafts")
    def restore_plan_draft(plan_id: str, session: Annotated[Row, Depends(current_session)]):
        """B07.3: create a new *pending* draft from an existing committed
        plan belonging to the caller's session -- never someone else's
        (404, not revealing existence). The restored draft is pinned to the
        *current* snapshot/version (not the old plan's), so it still has to
        pass the normal stale-snapshot check and an explicit confirm tap
        (with a fresh Idempotency-Key) to actually become a new plan
        version. The old plan row is never mutated: `confirm_plan` inserts
        a brand-new `plans` row with `previous_plan_id` pointing back at it
        (plans are append-only, per `docs/codemap.md`).
        """
        with db() as connection:
            profile = _load_profile(connection, session.id)
            plan_row = connection.execute(
                select(plans.c.id, plans.c.result_json).where(
                    plans.c.id == plan_id, plans.c.session_id == session.id
                )
            ).first()
        if plan_row is None:
            _record_audit(
                "plan.restore_rejected",
                session.id,
                object_id=plan_id,
                metadata={"reason": "plan_not_found"},
            )
            raise HTTPException(status_code=404, detail="plan not found")

        draft_id = str(uuid4())
        now = datetime.now(UTC)
        with engine.begin() as connection:
            connection.execute(
                drafts.insert().values(
                    id=draft_id,
                    session_id=session.id,
                    base_snapshot_id=profile["snapshot_id"],
                    base_version=profile["version"],
                    kind="restore",
                    result_json={"result": plan_row.result_json, "previous_plan_id": plan_row.id},
                    status="pending",
                    created_at=now,
                    expires_at=now + PLAN_DRAFT_TTL,
                )
            )
            write_audit_event(
                connection,
                session_id=session.id,
                event_type="plan.restore_draft_created",
                request_id=str(uuid4()),
                object_id=draft_id,
                metadata={"previous_plan_id": plan_row.id},
            )
        return {
            "draft_id": draft_id,
            "status": "pending",
            "base_snapshot_id": profile["snapshot_id"],
            "base_version": profile["version"],
            "preview": plan_row.result_json,
        }

    @app.post("/plans/{draft_id}/confirm")
    def confirm_plan_route(
        draft_id: str,
        session: Annotated[Row, Depends(current_session)],
        idempotency_key: str | None = Header(default=None),
    ):
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(status_code=400, detail="Idempotency-Key required (max 128 chars)")
        try:
            with engine.begin() as connection:
                receipt = confirm_plan(
                    connection,
                    session_id=session.id,
                    draft_id=draft_id,
                    idempotency_key=idempotency_key,
                    request_id=str(uuid4()),
                )
                complete_agent_workflow_for_draft(
                    connection, session_id=session.id, draft_id=draft_id
                )
        except DraftNotFound as exc:
            _record_audit(
                "plan.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "draft_not_found"},
            )
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DraftNotPending as exc:
            _record_audit(
                "plan.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "draft_not_pending"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except StaleSnapshot as exc:
            _record_audit(
                "plan.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "stale_snapshot"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except IdempotencyKeyConflict as exc:
            _record_audit(
                "plan.confirm_rejected",
                session.id,
                object_id=draft_id,
                metadata={"reason": "idempotency_key_conflict"},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "plan_id": receipt.plan_id,
            "draft_id": receipt.draft_id,
            "status": receipt.status,
            "version": receipt.version,
            "committed_at": receipt.committed_at,
        }

    @app.get("/plans")
    def list_plans_route(session: Annotated[Row, Depends(current_session)]):
        with db() as connection:
            return {"plans": list_plans(connection, session_id=session.id)}

    turn_ids: dict[str, int] = defaultdict(int)
    turn_ids_lock = Lock()

    def _next_turn_id(session_id: str) -> int:
        # This counter is process-local for the local/demo deployment. The
        # browser never supplies or increments the authoritative turn ID.
        with turn_ids_lock:
            turn_ids[session_id] += 1
            return turn_ids[session_id]

    def _planning_profile(
        connection: Connection, *, session_id: str, snapshot_id: str
    ) -> ProfileReadResult:
        context = bind_authenticated_read_context(
            connection,
            authenticated_session_id=session_id,
            expected_snapshot_id=snapshot_id,
        )
        result = ReadToolRegistry(context).execute(ReadToolRegistry.PROFILE, {})
        assert isinstance(result, ProfileReadResult)
        return result

    def _assert_planning_pin(
        connection: Connection,
        *,
        session_id: str,
        snapshot_id: str,
        base_version: int,
    ) -> None:
        row = connection.execute(
            select(sessions.c.version, sessions.c.current_snapshot_id)
            .where(sessions.c.id == session_id)
            .with_for_update()
        ).first()
        if (
            row is None
            or row.version != base_version
            or row.current_snapshot_id != snapshot_id
        ):
            raise HTTPException(
                status_code=409,
                detail="planning snapshot/version is stale; refetch GET /profile and restart",
            )

    def _goal_descriptors(profile: ProfileReadResult) -> list[dict[str, Any]]:
        return [
            {
                "goal_id": goal.goal_id,
                "name": goal.name,
                "target_vnd": goal.target_vnd,
                "funded_vnd": goal.funded_vnd,
                "deadline": goal.deadline.isoformat(),
                "priority": goal.priority,
                "hard_deadline": goal.hard_deadline,
            }
            for goal in profile.goals
        ]

    def _planning_horizon_issue(
        horizon_date: date, profile: ProfileReadResult
    ) -> str | None:
        if not profile.goals:
            return "Hồ sơ hiện chưa có mục tiêu để lập kế hoạch."
        if any(goal.deadline < profile.as_of for goal in profile.goals):
            return "Có mục tiêu đã quá hạn trong hồ sơ; hãy cập nhật hồ sơ trước khi tối ưu."
        if horizon_date < profile.as_of:
            return f"Hãy chọn ngày từ {profile.as_of.isoformat()} trở đi."
        if horizon_date > profile.as_of + MAX_HORIZON:
            return "Ngày tính đến cần nằm trong 10 năm kể từ ngày hồ sơ."
        first_stress_month = _add_months(date(profile.as_of.year, profile.as_of.month, 1), 1)
        stress_month_end = _add_months(first_stress_month, 1) - timedelta(days=1)
        required_date = max([stress_month_end, *(goal.deadline for goal in profile.goals)])
        if horizon_date < required_date:
            return (
                "Ngày tính đến cần bao phủ mọi hạn mục tiêu và hết tháng kiểm tra dự báo; "
                f"hãy nêu ngày từ {required_date.isoformat()} trở đi."
            )
        return None

    def _planning_default_horizon(profile: ProfileReadResult) -> date:
        """Return a safe demo horizon covering every goal and the next stress month."""
        stress_month_start = _add_months(date(profile.as_of.year, profile.as_of.month, 1), 1)
        stress_month_end = _add_months(stress_month_start, 1) - timedelta(days=1)
        return max([stress_month_end, *(goal.deadline for goal in profile.goals)])

    def _planning_voice_goal_name(name: str) -> str:
        return {
            "emergency fund": "quỹ khẩn cấp",
            "annual travel": "du lịch",
        }.get(fold_text(name), name)

    def _planning_cashflow_summary(snapshot: Snapshot, horizon_date: date) -> dict[str, Any]:
        """Summarize the lowest existing cashflow checkpoint and reserve gap."""
        result = safe_to_spend(snapshot, horizon_date)
        minimum_point = min(
            result["series"],
            key=lambda point: (point["balance_vnd"], point["date"]),
        )
        return {
            "minimum_balance_vnd": result["minimum_balance_vnd"],
            "minimum_balance_date": minimum_point["date"],
            "reserve_shortfall_vnd": result["shortfall_vnd"],
        }

    def _planning_option_output(
        *,
        snapshot: Snapshot,
        stress_snapshot: Snapshot,
        horizon_date: date,
        goals: list[GoalSpec],
        result: dict[str, Any],
        planned_before: dict[str, Any],
        stress_before: dict[str, Any],
        forecast_month_start: date,
    ) -> dict[str, Any]:
        allocation = result["allocation"]
        allocation_items = tuple(
            CashItem(goal.deadline, -allocation[goal.goal_id], f"goal allocation {goal.goal_id}")
            for goal in goals
            if allocation[goal.goal_id] > 0
        )
        planned_after_snapshot = replace(
            snapshot, items=snapshot.items + allocation_items
        )
        stress_after_snapshot = replace(
            stress_snapshot, items=stress_snapshot.items + allocation_items
        )
        planned_after = _planning_cashflow_summary(planned_after_snapshot, horizon_date)
        stress_after = _planning_cashflow_summary(stress_after_snapshot, horizon_date)
        goal_funding = []
        for goal in goals:
            new_allocation = allocation[goal.goal_id]
            funded_at_deadline = goal.funded_vnd + new_allocation
            goal_funding.append(
                {
                    "goal_id": goal.goal_id,
                    "name": goal.name,
                    "deadline": goal.deadline.isoformat(),
                    "target_vnd": goal.target_vnd,
                    "already_funded_vnd": goal.funded_vnd,
                    "new_allocation_vnd": new_allocation,
                    "funded_at_deadline_vnd": funded_at_deadline,
                    "remaining_gap_vnd": goal.target_vnd - funded_at_deadline,
                }
            )
        draft_eligible = (
            result.get("feasible") is True
            and planned_after["reserve_shortfall_vnd"] == 0
            and stress_after["reserve_shortfall_vnd"] == 0
        )
        return {
            "allocation_timing": "goal_deadline_lump_sum",
            "goals": goal_funding,
            "planned": {
                "before_allocation": planned_before,
                "after_allocation": planned_after,
            },
            "stress": {
                "forecast_month_start": forecast_month_start.isoformat(),
                "before_allocation": stress_before,
                "after_allocation": stress_after,
            },
            "draft_eligible": draft_eligible,
        }

    def _allocation_deltas(options: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if len(options) != 2:
            return []
        baseline = {goal["goal_id"]: goal for goal in options[0]["planning_output"]["goals"]}
        changed = {goal["goal_id"]: goal for goal in options[1]["planning_output"]["goals"]}
        return [
            {
                "goal_id": goal_id,
                "name": baseline[goal_id]["name"],
                "baseline_option_vnd": baseline[goal_id]["new_allocation_vnd"],
                "changed_priority_option_vnd": changed[goal_id]["new_allocation_vnd"],
                "delta_vnd": (
                    changed[goal_id]["new_allocation_vnd"]
                    - baseline[goal_id]["new_allocation_vnd"]
                ),
            }
            for goal_id in baseline
        ]

    def _planning_comparison_text(
        deltas: list[dict[str, Any]],
        options: list[dict[str, Any]],
        priority_goal_name: str,
        horizon_date: date,
        priority_goal_id: str,
    ) -> str:
        def money(amount: int) -> str:
            return f"{amount:,}".replace(",", ".")

        spoken_goal_name = _planning_voice_goal_name(priority_goal_name)
        priority_delta = next(
            (item for item in deltas if item["goal_id"] == priority_goal_id), None
        )
        if priority_delta is None or priority_delta["delta_vnd"] == 0:
            allocation_text = (
                f"So với PA 1 dòng tiền dự kiến, PA 2 giữ nguyên phân bổ cho {spoken_goal_name}."
            )
        else:
            delta_vnd = priority_delta["delta_vnd"]
            direction = "tăng" if delta_vnd > 0 else "giảm"
            allocation_text = (
                f"So với PA 1 dòng tiền dự kiến, ưu tiên {spoken_goal_name} làm PA 2 "
                f"{direction} {money(abs(delta_vnd))} VND."
            )

        priority_output = options[1]["planning_output"]
        goal_output = next(
            goal for goal in priority_output["goals"] if goal["goal_id"] == priority_goal_id
        )
        gap = goal_output["remaining_gap_vnd"]
        goal_status = (
            f"{spoken_goal_name} còn thiếu {money(gap)} VND đến hạn {goal_output['deadline']}."
            if gap > 0
            else f"{spoken_goal_name} đạt mục tiêu vào hạn {goal_output['deadline']}."
        )

        planned = priority_output["planned"]["after_allocation"]
        planned_status = (
            f"PA 2 dòng tiền dự kiến thiếu sàn {money(planned['reserve_shortfall_vnd'])} VND "
            f"ngày {planned['minimum_balance_date']}"
            if planned["reserve_shortfall_vnd"]
            else "PA 2 dòng tiền dự kiến giữ được sàn dự trữ"
        )
        stress = priority_output["stress"]["after_allocation"]
        stress_month = priority_output["stress"]["forecast_month_start"]
        stress_status = (
            f"PA 2 stress tháng {stress_month} thiếu sàn {money(stress['reserve_shortfall_vnd'])} VND "
            f"ngày {stress['minimum_balance_date']}"
            if stress["reserve_shortfall_vnd"]
            else f"PA 2 stress tháng {stress_month} giữ được sàn dự trữ"
        )
        draft_status = (
            "đủ" if priority_output["draft_eligible"] else "chưa đủ"
        )
        return (
            f"Mình dùng mốc {horizon_date.isoformat()}. {allocation_text} {goal_status} "
            f"{planned_status}; {stress_status}. PA 2 {draft_status} điều kiện tạo nháp. "
            "Khoản phân bổ là một lần vào ngày hạn, không phải mức góp hàng tháng."
        )

    def _planning_response(
        *,
        record: WorkflowRecord,
        session_id: str,
        turn_id: int,
        assistant_text: str,
        events: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "session_id": session_id,
            "turn_id": turn_id,
            "snapshot_id": record.snapshot_id,
            "assistant_text": assistant_text,
            "events": events or [],
            "workflow_id": record.workflow_id,
            "workflow_revision": record.revision,
            "workflow": _planning_workflow_payload(record),
        }

    def _planning_missing_text(record: WorkflowRecord) -> str:
        state = record.state
        if not state.get("available_goals"):
            return (
                "Hồ sơ hiện chưa có mục tiêu đã xác nhận. Hãy thêm mục tiêu qua hồ sơ rồi "
                "bắt đầu lập kế hoạch lại."
            )
        missing = _planning_workflow_payload(record)["missing_fields"]
        if "goal" in missing and "horizon_date" in missing:
            return "Bạn muốn ưu tiên mục tiêu nào trong hồ sơ, và tính đến ngày nào? Hãy dùng ngày YYYY-MM-DD."
        if "goal" in missing:
            return "Hãy chọn đúng tên một mục tiêu trong hồ sơ để ưu tiên."
        if "horizon_date" in missing:
            return "Hãy cho biết ngày tính đến theo dạng YYYY-MM-DD."
        return "Hãy chọn phương án cần tạo bản nháp hoặc nêu mục tiêu/ngày mới để tính lại."

    def _persist_planning_step(
        *,
        current: WorkflowRecord,
        state: dict[str, Any],
        status: str,
        expected_revision: int,
    ) -> WorkflowRecord:
        try:
            with engine.begin() as connection:
                _assert_planning_pin(
                    connection,
                    session_id=current.session_id,
                    snapshot_id=current.snapshot_id,
                    base_version=current.base_version,
                )
                latest = get_agent_workflow(connection, session_id=current.session_id)
                if (
                    latest is None
                    or latest.workflow_id != current.workflow_id
                    or latest.revision != expected_revision
                ):
                    raise StaleWorkflowRevision("workflow revision is stale; reload the current task")
                return advance_agent_workflow(
                    connection,
                    current=latest,
                    expected_revision=expected_revision,
                    snapshot_id=current.snapshot_id,
                    base_version=current.base_version,
                    state=state,
                    status=status,  # type: ignore[arg-type]
                )
        except StaleWorkflowRevision as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def _plan_comparison(
        *,
        current: WorkflowRecord,
        state: dict[str, Any],
        expected_revision: int,
        turn_id: int,
    ) -> tuple[WorkflowRecord, dict[str, Any], str]:
        """Read typed profile/metric/forecast, calculate and persist two options."""
        try:
            with engine.begin() as connection:
                _assert_planning_pin(
                    connection,
                    session_id=current.session_id,
                    snapshot_id=current.snapshot_id,
                    base_version=current.base_version,
                )
                latest = get_agent_workflow(connection, session_id=current.session_id)
                if (
                    latest is None
                    or latest.workflow_id != current.workflow_id
                    or latest.revision != expected_revision
                ):
                    raise StaleWorkflowRevision("workflow revision is stale; reload the current task")

                profile = _load_profile(connection, current.session_id)
                read_context = bind_authenticated_read_context(
                    connection,
                    authenticated_session_id=current.session_id,
                    expected_snapshot_id=current.snapshot_id,
                )
                reader = ReadToolRegistry(read_context)
                typed_profile = reader.execute(ReadToolRegistry.PROFILE, {})
                forecast = reader.execute(ReadToolRegistry.MONTHLY_FORECAST, {})
                assert isinstance(typed_profile, ProfileReadResult)
                assert isinstance(forecast, MonthlyForecastReadResult)
                preferences = reader.execute(ReadToolRegistry.PREFERENCES, {})
                assert isinstance(preferences, ProfilePreferencesReadResult)
                cutoff = forecast.provenance.cutoff
                period_start = date(cutoff.year, cutoff.month, 1)
                metric = reader.execute(
                    ReadToolRegistry.METRIC,
                    {
                        "metric": "net_cashflow",
                        "source": "ledger",
                        "metric_version": "v2",
                        "period": f"{period_start.isoformat()}:{cutoff.isoformat()}",
                    },
                )
                if metric.value is None or type(metric.value) is not int:
                    raise SemanticLayerError("latest complete ledger month has no typed VND metric")
                if (
                    typed_profile.snapshot_id != current.snapshot_id
                    or metric.snapshot_id != current.snapshot_id
                    or forecast.snapshot_id != current.snapshot_id
                ):
                    raise StaleReadSnapshot("planning inputs changed; retry with the current profile")

                horizon_date = date.fromisoformat(state["horizon_date"])
                snapshot = _finance_snapshot(profile)
                goal_specs = [
                    GoalSpec(
                        goal_id=goal.goal_id,
                        name=goal.name,
                        target_vnd=goal.target_vnd,
                        funded_vnd=goal.funded_vnd,
                        deadline=goal.deadline,
                        priority=goal.priority,
                        hard_deadline=goal.hard_deadline,
                    )
                    for goal in typed_profile.goals
                ]
                selected_goal = next(
                    goal for goal in goal_specs if goal.goal_id == state["selected_goal_id"]
                )
                month_start = _add_months(
                    date(typed_profile.as_of.year, typed_profile.as_of.month, 1), 1
                )
                monthly_forecast = MonthlyForecast(
                    snapshot_id=current.snapshot_id,
                    month_start=month_start,
                    predicted_income_vnd=forecast.predicted_income_vnd,
                    predicted_expense_vnd=forecast.predicted_expense_vnd,
                    predicted_cash_outflow_vnd=forecast.predicted_cash_outflow_vnd,
                    source="synthetic_ledger",
                    basis=forecast.provenance.basis,
                    seed_version=forecast.provenance.seed_version,
                    cutoff_date=forecast.provenance.cutoff,
                )
                forecast_summary = _planning_forecast_payload(forecast.provenance)
                forecast_summary.update(
                    {
                        "predicted_income_vnd": forecast.predicted_income_vnd,
                        "predicted_personal_expense_vnd": forecast.predicted_expense_vnd,
                        "predicted_cash_outflow_vnd": forecast.predicted_cash_outflow_vnd,
                        "predicted_net_vnd": forecast.predicted_net_vnd,
                        "risk_month_start": month_start.isoformat(),
                        "risk_month_end": (
                            _add_months(month_start, 1) - timedelta(days=1)
                        ).isoformat(),
                        "risk_uses_rolling_baseline": True,
                    }
                )
                risk = compare_monthly_forecast_risk(snapshot, monthly_forecast, horizon_date)
                stress_snapshot = forecast_stress_snapshot(
                    snapshot, monthly_forecast, horizon_date
                )
                planned_before = _planning_cashflow_summary(snapshot, horizon_date)
                stress_before = _planning_cashflow_summary(stress_snapshot, horizon_date)
                priority_payload = asdict(preferences)
                priority_payload["snapshot_id"] = preferences.snapshot_id
                priority_hint = preferences.confirmed_choices.priority_hint
                current_result = optimize_goals(
                    snapshot, goal_specs, horizon_date, priority_hint, risk
                )
                prioritized_hint = dict(priority_hint)
                if not selected_goal.hard_deadline:
                    prioritized_hint[selected_goal.goal_id] = (
                        prioritized_hint.get(selected_goal.goal_id, 0.0) + 100.0
                    )
                priority_result = optimize_goals(
                    snapshot, goal_specs, horizon_date, prioritized_hint, risk
                )
                revision = expected_revision + 1
                profile_goal_ids = [goal["id"] for goal in profile["goals"]]
                option_results = (current_result, priority_result)
                scenario_records = []
                for option_number, result in enumerate(option_results, start=1):
                    assumptions = {
                        "horizon_date": horizon_date.isoformat(),
                        # Match the canonical snapshot row order used by the
                        # existing plan-draft validator. The typed profile
                        # tool sorts goals for display, which is a different
                        # order for some seeded profiles.
                        "goal_ids": profile_goal_ids,
                        "forecast_month_start": month_start.isoformat(),
                        "workflow_id": current.workflow_id,
                        "workflow_revision": revision,
                        "workflow_option": option_number,
                        "priority_goal_id": selected_goal.goal_id,
                        "priority_strategy": (
                            "profile_priorities"
                            if option_number == 1
                            else "selected_goal_first_soft_priority"
                        ),
                        "latest_metric": {
                            "metric": metric.metric,
                            "metric_version": metric.metric_version,
                            "source": metric.source,
                            "period": metric.period,
                        },
                        "forecast": forecast_summary,
                        "preference": priority_payload,
                    }
                    scenario_records.append(
                        create_scenario(
                            connection,
                            session_id=current.session_id,
                            snapshot_id=current.snapshot_id,
                            base_version=current.base_version,
                            kind="optimization",
                            assumptions=assumptions,
                            result=result,
                        )
                    )
                compared = get_scenarios_for_comparison(
                    connection,
                    session_id=current.session_id,
                    scenario_ids=[item.scenario_id for item in scenario_records],
                    horizon_date=horizon_date.isoformat(),
                )
                state.update(
                    {
                        "available_goals": _goal_descriptors(typed_profile),
                        "forecast": forecast_summary,
                        "metric_period": metric.period,
                        "scenario_ids": [item.scenario_id for item in compared],
                        "draft_id": None,
                    }
                )
                comparison = {
                    "snapshot_id": current.snapshot_id,
                    "horizon_date": horizon_date.isoformat(),
                    "assumptions_note": (
                        "Hai phương án dùng cùng hồ sơ, kỳ dự báo tổng hợp và phép tối ưu VND nguyên. "
                        "Phương án 2 ưu tiên mục tiêu đã chọn trong nhóm mục tiêu mềm; hạn cứng vẫn giữ nguyên."
                    ),
                    "workflow_id": current.workflow_id,
                    "workflow_revision": revision,
                    "options": [
                        {
                            "scenario_id": record.scenario_id,
                            "assumptions": record.assumptions,
                            "result": record.result,
                            "planning_output": _planning_option_output(
                                snapshot=snapshot,
                                stress_snapshot=stress_snapshot,
                                horizon_date=horizon_date,
                                goals=goal_specs,
                                result=record.result,
                                planned_before=planned_before,
                                stress_before=stress_before,
                                forecast_month_start=month_start,
                            ),
                            "created_at": record.created_at,
                        }
                        for record in compared
                    ],
                }
                comparison["allocation_deltas"] = _allocation_deltas(comparison["options"])
                assistant_text = _planning_comparison_text(
                    comparison["allocation_deltas"],
                    comparison["options"],
                    selected_goal.name,
                    horizon_date,
                    selected_goal.goal_id,
                )
                state["last_comparison"] = {
                    "workflow_revision": revision,
                    "snapshot_id": current.snapshot_id,
                    "horizon_date": horizon_date.isoformat(),
                    "priority_goal_id": selected_goal.goal_id,
                    "priority_goal_name": selected_goal.name,
                    "reserve_vnd": snapshot.reserve_vnd,
                    "allocation_deltas": comparison["allocation_deltas"],
                    "scenario_ids": [item.scenario_id for item in compared],
                    "options": [
                        {
                            "scenario_id": option["scenario_id"],
                            "planning_output": option["planning_output"],
                        }
                        for option in comparison["options"]
                    ],
                    "assistant_text": assistant_text,
                }
                updated = advance_agent_workflow(
                    connection,
                    current=latest,
                    expected_revision=expected_revision,
                    snapshot_id=current.snapshot_id,
                    base_version=current.base_version,
                    state=state,
                    status="comparison_ready",
                )
                return updated, comparison, assistant_text
        except StaleWorkflowRevision as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except StaleReadSnapshot as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (LedgerDatasetNotFoundError, InsufficientLedgerHistoryError, LedgerForecastError,
                LedgerDatasetNotFound, LedgerPeriodNotCovered, SemanticLayerError):
            retry_state = dict(state)
            retry_state.update({"forecast": None, "metric_period": None, "scenario_ids": []})
            updated = _persist_planning_step(
                current=current,
                state=retry_state,
                status="collecting",
                expected_revision=expected_revision,
            )
            return (
                updated,
                {},
                "Chưa thể xác minh đủ lịch sử giao dịch tổng hợp để tính phương án. Chưa có scenario hoặc bản nháp nào được tạo.",
            )

    def _planning_event(
        *,
        session_id: str,
        turn_id: int,
        snapshot_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        event = UiEvent(
            schema_version=1,
            session_id=session_id,
            turn_id=turn_id,
            tool_call_id=str(uuid4()),
            snapshot_id=snapshot_id,
            type=event_type,
            payload=payload,
        )
        if not accept_event(
            event,
            session_id=session_id,
            active_turn=turn_id,
            snapshot_id=snapshot_id,
        ):
            raise HTTPException(status_code=409, detail="generated UI event is stale")
        return asdict(event)

    def _create_planning_draft(
        *,
        current: WorkflowRecord,
        option_number: int,
        session: Row,
        turn_id: int,
    ) -> tuple[WorkflowRecord, dict[str, Any], str]:
        if current.status != "comparison_ready" or option_number not in (1, 2):
            raise HTTPException(status_code=409, detail="there is no current comparison option to draft")
        comparison_state = current.state.get("last_comparison", {})
        option_label = (
            "giữ ưu tiên hiện tại"
            if option_number == 1
            else f"ưu tiên {_planning_voice_goal_name(comparison_state.get('priority_goal_name', 'mục tiêu đã chọn'))}"
        )
        scenario_ids = current.state.get("scenario_ids", [])
        if len(scenario_ids) != 2 or option_number > len(scenario_ids):
            raise HTTPException(status_code=409, detail="the comparison option is stale")
        scenario_id = scenario_ids[option_number - 1]
        reserved_state = dict(current.state)
        reserved_state.update(
            {
                "draft_id": None,
                "draft_in_progress": True,
                "draft_source_scenario_id": scenario_id,
                "draft_source_revision": current.revision,
            }
        )
        try:
            with engine.begin() as connection:
                _assert_planning_pin(
                    connection,
                    session_id=current.session_id,
                    snapshot_id=current.snapshot_id,
                    base_version=current.base_version,
                )
                latest = get_agent_workflow(connection, session_id=current.session_id)
                if (
                    latest is None
                    or latest.workflow_id != current.workflow_id
                    or latest.revision != current.revision
                    or latest.status != "comparison_ready"
                    or latest.state.get("scenario_ids") != scenario_ids
                ):
                    raise StaleWorkflowRevision("workflow revision is stale; reload the current task")
                reserved = advance_agent_workflow(
                    connection,
                    current=latest,
                    expected_revision=current.revision,
                    snapshot_id=current.snapshot_id,
                    base_version=current.base_version,
                    state=reserved_state,
                    status="awaiting_confirmation",
                )
        except StaleWorkflowRevision as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        try:
            draft = create_plan_draft(
                PlanDraftRequest(
                    scenario_id=scenario_id,
                    base_snapshot_id=current.snapshot_id,
                    base_version=current.base_version,
                ),
                session,
            )
        except HTTPException:
            # The draft route rejected this option. Preserve the monotonic
            # revision and return the workflow to a usable comparison so a
            # subsequent user turn can choose another option or adjust it.
            with engine.begin() as connection:
                latest = get_agent_workflow(connection, session_id=current.session_id)
                if (
                    latest is not None
                    and latest.workflow_id == current.workflow_id
                    and latest.revision == reserved.revision
                    and latest.state.get("draft_in_progress") is True
                ):
                    session_state = connection.execute(
                        select(sessions.c.version, sessions.c.current_snapshot_id).where(
                            sessions.c.id == current.session_id
                        )
                    ).first()
                    if (
                        session_state is None
                        or session_state.version != current.base_version
                        or session_state.current_snapshot_id != current.snapshot_id
                    ):
                        invalidated_state = dict(current.state)
                        invalidated_state["invalidated"] = True
                        update_agent_workflow_state(
                            connection,
                            current=latest,
                            state=invalidated_state,
                            status="completed",
                        )
                        assistant_text = (
                            "Hồ sơ đã đổi trong lúc tạo bản nháp. Hãy tải lại hồ sơ và bắt đầu kế hoạch mới."
                        )
                    else:
                        updated = update_agent_workflow_state(
                            connection,
                            current=latest,
                            state=current.state,
                            status="comparison_ready",
                        )
                        assistant_text = (
                            f"PA {option_number}, {option_label}, chưa qua kiểm tra tạo bản nháp. "
                            "Hãy chọn phương án còn lại hoặc đổi điều kiện để tính lại."
                        )
                        latest = updated
                    return latest, {}, assistant_text
            raise

        with engine.begin() as connection:
            latest = get_agent_workflow(connection, session_id=current.session_id)
            if (
                latest is None
                or latest.workflow_id != current.workflow_id
                or latest.revision != reserved.revision
                or latest.status != "awaiting_confirmation"
                or latest.state.get("draft_source_scenario_id") != scenario_id
            ):
                raise HTTPException(status_code=409, detail="workflow changed while creating the draft")
            final_state = dict(latest.state)
            final_state["draft_id"] = draft["draft_id"]
            final_state["draft_in_progress"] = False
            final_state.pop("draft_source_scenario_id", None)
            final_state.pop("draft_source_revision", None)
            updated = update_agent_workflow_state(
                connection,
                current=latest,
                state=final_state,
                status="awaiting_confirmation",
            )
        payload = dict(draft)
        payload.update({"workflow_id": updated.workflow_id, "workflow_revision": updated.revision})
        event = _planning_event(
            session_id=session.id,
            turn_id=turn_id,
            snapshot_id=updated.snapshot_id,
            event_type="ui.draft",
            payload=payload,
        )
        return (
            updated,
            event,
            f"Đã tạo bản nháp PA {option_number}, {option_label}. Đang chờ bạn xác nhận trên màn hình; chưa có kế hoạch nào được lưu.",
        )

    def _planning_control_intent(text: str) -> str | None:
        folded = fold_text(text)
        normalized = folded.strip(" .,!?;:\"'()")
        if "luu luon" in folded or ("dong y" in folded and "luu" in folded):
            return "confirm_attempt"
        if any(
            normalized == marker or normalized.startswith(marker + " ")
            for marker in ("dung o day", "dung lai", "tam dung", "ket thuc")
        ):
            return "stop"
        if any(marker in folded for marker in ("nhac lai", "noi lai", "lap lai")):
            return "repeat"
        asks_calculation = any(
            marker in folded
            for marker in ("tinh the nao", "tinh sao", "vi sao", "cach tinh", "so do tinh")
        )
        allocation_topic = any(
            marker in folded
            for marker in ("phan bo", "khoan danh", "muc tieu", "quy khan cap", "du lich")
        )
        reserve_topic = any(
            marker in folded
            for marker in ("du phong", "san du tru", "du tru", "so du day", "stress", "lich du kien")
        )
        if asks_calculation and allocation_topic and not reserve_topic:
            return "explain_allocation"
        if asks_calculation and reserve_topic and not allocation_topic:
            return "explain_reserve"
        if asks_calculation:
            return "explain"
        if normalized in ("phan bo", "khoan phan bo", "khoan danh cho muc tieu", "khoan danh cho du lich"):
            return "explain_allocation"
        if normalized in ("du phong", "phan du phong", "san du tru", "stress", "du tru"):
            return "explain_reserve"
        return None

    def _planning_control_reply(
        *,
        record: WorkflowRecord,
        session_id: str,
        turn_id: int,
        intent: str,
    ) -> dict[str, Any]:
        state = record.state
        if intent == "confirm_attempt":
            if state.get("draft_id"):
                text = "Mình chưa lưu kế hoạch bằng lời nói. Bản nháp vẫn chờ bạn bấm xác nhận trên màn hình."
            else:
                text = "Mình chưa lưu kế hoạch. Hãy tạo bản nháp trước; việc lưu cần xác nhận trên màn hình."
            return _planning_response(
                record=record, session_id=session_id, turn_id=turn_id, assistant_text=text
            )
        if intent == "stop":
            if state.get("draft_id"):
                text = "Được, mình dừng ở đây. Bản nháp vẫn chờ bạn xác nhận trên màn hình."
            else:
                text = "Được, mình dừng phần tư vấn ở đây. Bạn có thể tiếp tục sau."
            return _planning_response(
                record=record, session_id=session_id, turn_id=turn_id, assistant_text=text
            )

        last = state.get("last_comparison")
        if (
            not isinstance(last, dict)
            or last.get("snapshot_id") != record.snapshot_id
            or last.get("scenario_ids") != state.get("scenario_ids")
            or len(last.get("options", [])) != 2
        ):
            if intent == "repeat" and state.get("draft_id"):
                text = "Bản nháp đang chờ bạn xác nhận trên màn hình; kế hoạch chưa được lưu."
            elif intent == "repeat":
                text = _planning_missing_text(record)
            else:
                text = "Mình chưa có kết quả so sánh hiện hành để giải thích. Hãy chọn mục tiêu và tính phương án trước."
            return _planning_response(
                record=record, session_id=session_id, turn_id=turn_id, assistant_text=text
            )

        if intent == "repeat":
            text = str(last["assistant_text"])
        else:
            def money(amount: int) -> str:
                return f"{amount:,}".replace(",", ".")

            selected_delta = next(
                (
                    item
                    for item in last["allocation_deltas"]
                    if item["goal_id"] == last["priority_goal_id"]
                ),
                None,
            )
            output = last["options"][1]["planning_output"]
            goal = next(
                item for item in output["goals"] if item["goal_id"] == last["priority_goal_id"]
            )
            if selected_delta is None:
                allocation_explanation = "Hai phương án không có chênh lệch phân bổ cho mục tiêu ưu tiên."
            else:
                delta = selected_delta["delta_vnd"]
                allocation_explanation = (
                    f"Chênh phân bổ cho {_planning_voice_goal_name(last['priority_goal_name'])} là PA2 trừ PA1: "
                    f"{money(selected_delta['changed_priority_option_vnd'])} trừ "
                    f"{money(selected_delta['baseline_option_vnd'])} = {money(delta)} VND."
                )
            planned = output["planned"]["after_allocation"]
            stress = output["stress"]["after_allocation"]
            planned_gap = planned["reserve_shortfall_vnd"]
            stress_gap = stress["reserve_shortfall_vnd"]
            reserve_explanation = (
                f"Thiếu sàn bằng mức dự trữ {money(last['reserve_vnd'])} trừ số dư đáy, "
                "có sàn 0: "
                f"PA2 dự kiến đáy {money(planned['minimum_balance_vnd'])} VND ngày "
                f"{planned['minimum_balance_date']} (thiếu {money(planned_gap)} VND); "
                f"stress tháng {output['stress']['forecast_month_start']} đáy "
                f"{money(stress['minimum_balance_vnd'])} VND ngày {stress['minimum_balance_date']} "
                f"(thiếu {money(stress_gap)} VND)."
            )
            if intent == "explain":
                text = (
                    f"Bạn muốn nghe cách tính khoản phân bổ cho "
                    f"{_planning_voice_goal_name(last['priority_goal_name'])} hay mức dự phòng?"
                )
            elif intent == "explain_allocation":
                text = (
                    f"{allocation_explanation} {_planning_voice_goal_name(last['priority_goal_name'])} có "
                    f"{money(goal['already_funded_vnd'])} VND hiện có và dự kiến thêm "
                    f"{money(goal['new_allocation_vnd'])} VND; còn thiếu "
                    f"{money(goal['remaining_gap_vnd'])} VND tại hạn {goal['deadline']}."
                )
            else:
                text = reserve_explanation
        return _planning_response(
            record=record, session_id=session_id, turn_id=turn_id, assistant_text=text
        )

    def _planning_option_reference(
        request: OptionRequest, current: WorkflowRecord, session: Row, turn_id: int
    ) -> dict[str, Any]:
        last = current.state.get("last_comparison")
        ids = tuple(current.state.get("scenario_ids", []))

        def reply(text: str) -> dict[str, Any]:
            return _planning_response(
                record=current, session_id=session.id, turn_id=turn_id, assistant_text=text
            )

        if not isinstance(last, dict) or len(ids) != 2 or tuple(last.get("scenario_ids", [])) != ids:
            return reply("Chưa có hai phương án hiện hành. Bạn hãy tính phương án trước nhé.")
        if current.status == "completed":
            return reply("Phần lập kế hoạch này đã kết thúc. Bạn có thể bắt đầu một kế hoạch mới.")
        if request.action == "compare":
            return reply(last["assistant_text"])
        scope = (current.workflow_id, current.revision)
        options = shown_options.get(session.id, current.snapshot_id, current.base_version, scope)
        if options is None or options.scenario_ids != ids:
            options = ShownOptions(current.snapshot_id, current.base_version, turn_id, ids, last["horizon_date"], scope)
        number = option_number(request, options)
        if number is None:
            return reply("Bạn muốn nói đến phương án 1 hay phương án 2?")
        if request.action == "choose":
            if current.status == "awaiting_confirmation":
                return reply("Bản nháp vẫn đang chờ bạn xác nhận trên màn hình.")
            updated, event, text = _create_planning_draft(
                current=current, option_number=number, session=session, turn_id=turn_id
            )
            return _planning_response(
                record=updated, session_id=session.id, turn_id=turn_id,
                assistant_text=text, events=[event] if event else [],
            )
        shown_options.save(session.id, replace(options, turn_id=turn_id, focused=number))
        output = last["options"][number - 1]["planning_output"]
        planned = output["planned"]["after_allocation"]
        stress = output["stress"]["after_allocation"]
        label = (
            "giữ ưu tiên hiện tại" if number == 1
            else f"ưu tiên {_planning_voice_goal_name(last['priority_goal_name'])}"
        )
        return reply(
            f"Phương án {number}, {label}. "
            f"Thiếu so với quỹ dự phòng theo lịch dự kiến là "
            f"{format_vnd(planned['reserve_shortfall_vnd'], channel='text')}. "
            f"Trong kịch bản bất lợi, phần thiếu là "
            f"{format_vnd(stress['reserve_shortfall_vnd'], channel='text')}."
        )

    def _agent_planning_turn(
        body: AgentTurnRequest,
        session: Row,
        profile: dict[str, Any],
        turn_id: int,
        start_hints: PlanningHints | None = None,
    ) -> dict[str, Any] | None:
        """Planning workflow turn.

        ``start_hints`` comes from the LLM fallback when the rule parser did not
        recognize a planning request; goal names are resolved to IDs here.
        """
        start = body.workflow_id is None
        if start and start_hints is None and not is_planning_start(body.input_text):
            return None

        if start:
            try:
                with engine.begin() as connection:
                    _assert_planning_pin(
                        connection,
                        session_id=session.id,
                        snapshot_id=profile["snapshot_id"],
                        base_version=profile["version"],
                    )
                    typed_profile = _planning_profile(
                        connection, session_id=session.id, snapshot_id=profile["snapshot_id"]
                    )
                    command = (
                        start_hints.to_command(typed_profile.goals)
                        if start_hints is not None
                        else parse_planning_command(
                            body.input_text, available_goals=typed_profile.goals
                        )
                    )
                    available_goals = _goal_descriptors(typed_profile)
                    state: dict[str, Any] = {
                        "available_goals": available_goals,
                        "selected_goal_id": command.goal_id,
                        "horizon_date": None,
                        "forecast": None,
                        "metric_period": None,
                        "scenario_ids": [],
                        "draft_id": None,
                    }
                    horizon_issue = None
                    if command.invalid_date:
                        horizon_issue = "Hãy nêu đúng một ngày hợp lệ theo dạng YYYY-MM-DD."
                    elif command.horizon_date is not None:
                        horizon_issue = _planning_horizon_issue(command.horizon_date, typed_profile)
                        if horizon_issue is None:
                            state["horizon_date"] = command.horizon_date.isoformat()
                    elif command.used_goal_alias:
                        recommended_horizon = _planning_default_horizon(typed_profile)
                        horizon_issue = _planning_horizon_issue(recommended_horizon, typed_profile)
                        if horizon_issue is None:
                            state["horizon_date"] = recommended_horizon.isoformat()
                            state["horizon_recommended"] = True
                    workflow = open_agent_workflow(
                        connection,
                        session_id=session.id,
                        snapshot_id=profile["snapshot_id"],
                        base_version=profile["version"],
                        state=state,
                    )
            except ActiveWorkflowExists as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except StaleWorkflowRevision as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

            if command.ambiguous_goal:
                assistant_text = "Tên mục tiêu khớp nhiều mục trong hồ sơ. Hãy chọn một tên mục tiêu chính xác."
                if state.get("horizon_recommended"):
                    assistant_text = (
                        f"Mình đề xuất mốc {state['horizon_date']} để bao phủ các hạn mục tiêu "
                        "và hết tháng kiểm tra stress. "
                        + assistant_text
                    )
                return _planning_response(
                    record=workflow,
                    session_id=session.id,
                    turn_id=turn_id,
                    assistant_text=assistant_text,
                )
            if horizon_issue is not None:
                return _planning_response(
                    record=workflow,
                    session_id=session.id,
                    turn_id=turn_id,
                    assistant_text=horizon_issue,
                )
            if not workflow.state.get("selected_goal_id") or not workflow.state.get("horizon_date"):
                missing_text = _planning_missing_text(workflow)
                if workflow.state.get("horizon_recommended"):
                    missing_text = (
                        f"Mình đề xuất mốc {workflow.state['horizon_date']} để bao phủ các hạn mục tiêu "
                        "và hết tháng kiểm tra stress. "
                        + missing_text
                    )
                return _planning_response(
                    record=workflow,
                    session_id=session.id,
                    turn_id=turn_id,
                    assistant_text=missing_text,
                )
            updated, comparison, assistant_text = _plan_comparison(
                current=workflow,
                state=dict(workflow.state),
                expected_revision=workflow.revision,
                turn_id=turn_id,
            )
            events = []
            if comparison:
                events.append(
                    _planning_event(
                        session_id=session.id,
                        turn_id=turn_id,
                        snapshot_id=updated.snapshot_id,
                        event_type="ui.comparison",
                        payload=comparison,
                    )
                )
            return _planning_response(
                record=updated,
                session_id=session.id,
                turn_id=turn_id,
                assistant_text=assistant_text,
                events=events,
            )

        expected_revision = body.workflow_revision
        assert expected_revision is not None and body.workflow_id is not None
        with db() as connection:
            current = get_agent_workflow(connection, session_id=session.id)
            if (
                current is None
                or current.workflow_id != body.workflow_id
                or current.revision != expected_revision
            ):
                raise HTTPException(status_code=409, detail="workflow ID or revision is stale")
            if (
                current.snapshot_id != profile["snapshot_id"]
                or current.base_version != profile["version"]
            ):
                try:
                    invalidated_state = dict(current.state)
                    invalidated_state["invalidated"] = True
                    update_agent_workflow_state(
                        connection,
                        current=current,
                        state=invalidated_state,
                        status="completed",
                    )
                except StaleWorkflowRevision:
                    pass
                raise HTTPException(status_code=409, detail="workflow snapshot/version is stale; restart planning")
            option_request = parse_option_request(body.input_text)
            control_intent = _planning_control_intent(body.input_text)
            if control_intent is not None:
                return _planning_control_reply(
                    record=current,
                    session_id=session.id,
                    turn_id=turn_id,
                    intent=control_intent,
                )
            if option_request is None and current.status in ("completed", "awaiting_confirmation"):
                raise HTTPException(status_code=409, detail="workflow is no longer collecting options")
            read_context = bind_authenticated_read_context(
                connection,
                authenticated_session_id=session.id,
                expected_snapshot_id=profile["snapshot_id"],
            )
            typed_profile = ReadToolRegistry(read_context).execute(ReadToolRegistry.PROFILE, {})
            assert isinstance(typed_profile, ProfileReadResult)

        if option_request is not None:
            return _planning_option_reference(option_request, current, session, turn_id)

        command = parse_planning_command(body.input_text, available_goals=typed_profile.goals)
        if _planning_command_lacks_goal(command):
            # The rules found no goal (maybe only a date, maybe nothing). Ask
            # the model for a goal named in other words; a date the rules did
            # read stays authoritative.
            interpretation = _llm_interpret(
                body.input_text,
                as_of=date.fromisoformat(profile["as_of"]),
                goal_names=tuple(goal.name for goal in typed_profile.goals),
                planning_in_progress=True,
            )
            if interpretation is not None and interpretation.planning is not None:
                hinted = interpretation.planning.to_command(typed_profile.goals)
                command = PlanningCommand(
                    goal_id=hinted.goal_id,
                    horizon_date=command.horizon_date or hinted.horizon_date,
                    draft_option=hinted.draft_option,
                )
        if command.ambiguous_goal:
            return _planning_response(
                record=current,
                session_id=session.id,
                turn_id=turn_id,
                assistant_text="Tên mục tiêu khớp nhiều mục trong hồ sơ. Hãy nêu đúng một tên mục tiêu.",
            )
        if command.invalid_date:
            return _planning_response(
                record=current,
                session_id=session.id,
                turn_id=turn_id,
                assistant_text="Hãy nêu đúng một ngày hợp lệ theo dạng YYYY-MM-DD.",
            )

        state = dict(current.state)
        state["available_goals"] = _goal_descriptors(typed_profile)
        next_goal_id = command.goal_id or state.get("selected_goal_id")
        next_horizon = state.get("horizon_date")
        if command.horizon_date is not None:
            horizon_issue = _planning_horizon_issue(command.horizon_date, typed_profile)
            if horizon_issue is not None:
                return _planning_response(
                    record=current,
                    session_id=session.id,
                    turn_id=turn_id,
                    assistant_text=horizon_issue,
                )
            next_horizon = command.horizon_date.isoformat()
            state.pop("horizon_recommended", None)
        elif command.used_goal_alias and next_horizon is None:
            recommended_horizon = _planning_default_horizon(typed_profile)
            horizon_issue = _planning_horizon_issue(recommended_horizon, typed_profile)
            if horizon_issue is not None:
                return _planning_response(
                    record=current,
                    session_id=session.id,
                    turn_id=turn_id,
                    assistant_text=horizon_issue,
                )
            next_horizon = recommended_horizon.isoformat()
            state["horizon_recommended"] = True
        changed = (
            next_goal_id != state.get("selected_goal_id")
            or next_horizon != state.get("horizon_date")
        )
        if changed:
            state.update(
                {
                    "selected_goal_id": next_goal_id,
                    "horizon_date": next_horizon,
                    "forecast": None,
                    "metric_period": None,
                    "scenario_ids": [],
                    "draft_id": None,
                    "last_comparison": None,
                }
            )

        completeness = assess_task_completeness(
            typed_profile,
            task="goal_planning",
            goal_id=state.get("selected_goal_id"),
            horizon_date=(
                date.fromisoformat(state["horizon_date"])
                if state.get("horizon_date")
                else None
            ),
        )
        assert isinstance(completeness, ProfileCompletenessReadResult)
        ready = completeness.complete
        if ready and (changed or not state.get("scenario_ids")):
            updated, comparison, assistant_text = _plan_comparison(
                current=current,
                state=state,
                expected_revision=expected_revision,
                turn_id=turn_id,
            )
            events = []
            if comparison:
                events.append(
                    _planning_event(
                        session_id=session.id,
                        turn_id=turn_id,
                        snapshot_id=updated.snapshot_id,
                        event_type="ui.comparison",
                        payload=comparison,
                    )
                )
            return _planning_response(
                record=updated,
                session_id=session.id,
                turn_id=turn_id,
                assistant_text=assistant_text,
                events=events,
            )

        if command.draft_option is not None:
            updated, event, assistant_text = _create_planning_draft(
                current=current,
                option_number=command.draft_option,
                session=session,
                turn_id=turn_id,
            )
            return _planning_response(
                record=updated,
                session_id=session.id,
                turn_id=turn_id,
                assistant_text=assistant_text,
                events=[event] if event else [],
            )

        if changed:
            updated = _persist_planning_step(
                current=current,
                state=state,
                status="collecting",
                expected_revision=expected_revision,
            )
            return _planning_response(
                record=updated,
                session_id=session.id,
                turn_id=turn_id,
                assistant_text=_planning_missing_text(updated),
            )
        return _planning_response(
            record=current,
            session_id=session.id,
            turn_id=turn_id,
            assistant_text=_planning_missing_text(current),
        )

    def _read_registry_metric(
        session: Row, profile: dict[str, Any], arguments: dict[str, Any]
    ) -> Any:
        with db() as connection:
            read_context = bind_authenticated_read_context(
                connection,
                authenticated_session_id=session.id,
                expected_snapshot_id=profile["snapshot_id"],
            )
            return ReadToolRegistry(read_context).execute(ReadToolRegistry.METRIC, arguments)

    def _latest_covered_month(session: Row) -> tuple[date, date] | None:
        """Newest whole month inside the session's ledger history, or None without a ledger."""
        with db() as connection:
            end = connection.execute(
                select(demo_datasets.c.history_end).where(demo_datasets.c.session_id == session.id)
            ).scalar()
        if end is None:
            return None
        bounds = month_bounds(end.year, end.month)
        return bounds if bounds[1] <= end else _previous_month_bounds(bounds[0])

    def _named_year_reply(text: str, session: Row) -> str | None:
        """Say what the ledger covers when the person named a whole year it does not fully cover.

        Only an unnamed period may default to the latest month; a named one is never swapped.
        """
        year = named_year(text)
        if year is None:
            return None
        with db() as connection:
            row = connection.execute(
                select(demo_datasets.c.history_start, demo_datasets.c.history_end).where(
                    demo_datasets.c.session_id == session.id
                )
            ).first()
        if row is None:
            return None
        if row.history_start <= date(year, 1, 1) and date(year, 12, 31) <= row.history_end:
            return None
        covered = f"từ {row.history_start.month:02d}/{row.history_start.year} đến {row.history_end.month:02d}/{row.history_end.year}"
        outside = row.history_end < date(year, 1, 1) or row.history_start > date(year, 12, 31)
        return (
            f"Dữ liệu giao dịch mình có chỉ {covered}, nên "
            + (f"chưa có số liệu cho năm {year}. " if outside else f"chưa đủ cả năm {year}. ")
            + "Bạn thử hỏi một tháng nằm trong khoảng đó nhé."
        )

    def _previous_month_bounds(month_start: date) -> tuple[date, date]:
        previous = month_start - timedelta(days=1)
        return month_bounds(previous.year, previous.month)

    def _metric_turn_text(
        intent: TextIntent, session: Row, profile: dict[str, Any], user_text: str = ""
    ) -> str:
        """Answer a ledger metric question from the read-only metric tool."""
        arguments = intent.metric
        if (arguments is None or arguments.period_start is None) and not intent.period and user_text:
            out_of_range = _named_year_reply(user_text, session)
            if out_of_range is not None:
                return out_of_range
        if intent.kind == "historical_expense" and intent.period and not intent.invalid_fields:
            start_text, end_text = intent.period.split(":")
            arguments = MetricArguments(
                metric="actual_expense",
                period_start=date.fromisoformat(start_text),
                period_end=date.fromisoformat(end_text),
            )
        fallback_note = ""
        if arguments is not None:
            if arguments.ranking is not None and arguments.group_by != "month":
                return "Bạn muốn so sánh theo tháng nào, trong năm hay khoảng tháng nào?"
            if arguments.group_by == "month":
                if arguments.metric not in ("actual_expense", "total_income"):
                    return "Mình hiện chỉ so sánh các tháng theo chi tiêu thực tế hoặc thu nhập. Bạn muốn xem loại nào?"
                if arguments.period_start is None or arguments.period_end is None:
                    return "Bạn muốn so sánh các tháng trong năm nào hoặc khoảng tháng nào?"
        if (
            (arguments is None or arguments.period_start is None or arguments.period_end is None)
            and not intent.invalid_fields
        ):
            # The mock ledger is incomplete: an unspecified period means its newest month.
            latest = _latest_covered_month(session)
            if latest is not None:
                arguments = replace(
                    arguments
                    or MetricArguments(metric="actual_expense", period_start=None, period_end=None, breakdown=True),
                    period_start=latest[0],
                    period_end=latest[1],
                )
                fallback_note = (
                    f"Bạn chưa nói rõ tháng nên mình lấy tháng gần nhất có dữ liệu ({period_label(*latest)}). "
                )
        if arguments is None or arguments.period_start is None or arguments.period_end is None:
            return "Hãy nêu rõ một tháng và năm, ví dụ tháng 10/2026, để tra tổng chi tiêu thực tế."

        def query(start: date, end: date, **extra: Any) -> Any:
            call: dict[str, Any] = {
                "metric": arguments.metric,
                "source": "ledger",
                "period": f"{start.isoformat()}:{end.isoformat()}",
                "metric_version": "v2" if arguments.metric == "savings_rate" else "v1",
                **extra,
            }
            if arguments.category is not None:
                call["filters"] = {"category": arguments.category}
            return _read_registry_metric(session, profile, call)

        def run_query() -> Any:
            if arguments.group_by == "month":
                return query(arguments.period_start, arguments.period_end, group_by="month")
            if arguments.breakdown:
                return query(arguments.period_start, arguments.period_end, group_by="category")
            return query(arguments.period_start, arguments.period_end)

        try:
            try:
                result = run_query()
            except LedgerPeriodNotCovered as exc:
                if arguments.group_by == "month":
                    # Rank only complete covered months inside the requested period.
                    first = month_bounds(exc.covered_start.year, exc.covered_start.month)[0]
                    if first < exc.covered_start:
                        first = month_bounds(first.year, first.month)[1] + timedelta(days=1)
                    last = month_bounds(exc.covered_end.year, exc.covered_end.month)[1]
                    if last > exc.covered_end:
                        last = month_bounds(last.year, last.month)[0] - timedelta(days=1)
                    start = max(arguments.period_start, first)
                    end = min(arguments.period_end, last)
                    if start > end:
                        raise
                    fallback_note = (
                        f"Mình chỉ xét các tháng trọn vẹn có dữ liệu trong {period_label(start, end)}; "
                        "phần còn lại của kỳ bạn hỏi chưa có đủ dữ liệu. "
                    )
                    arguments = replace(arguments, period_start=start, period_end=end)
                    result = run_query()
                else:
                    # Keep the existing latest-month fallback for scalar/category questions only.
                    if exc.requested_start <= exc.covered_end:
                        raise
                    latest = month_bounds(exc.covered_end.year, exc.covered_end.month)
                    if latest[1] > exc.covered_end:
                        latest = _previous_month_bounds(latest[0])
                    fallback_note = (
                        f"Dữ liệu mình có chỉ đến {exc.covered_end.strftime('%d/%m/%Y')} nên mình lấy tháng gần nhất "
                        f"({period_label(*latest)}). "
                    )
                    arguments = replace(arguments, period_start=latest[0], period_end=latest[1])
                    result = run_query()
        except StaleReadSnapshot as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except LedgerDatasetNotFound:
            return (
                "Phiên này không có lịch sử giao dịch tổng hợp. Tôi chưa có số liệu "
                "thực tế để trả lời."
            )
        except LedgerPeriodNotCovered as exc:
            return (
                "Kỳ bạn hỏi nằm ngoài phạm vi dữ liệu giao dịch tổng hợp hiện có "
                f"({exc.covered_start.isoformat()} đến {exc.covered_end.isoformat()}). "
                "Tôi chưa có số liệu cho kỳ này."
            )
        except SemanticLayerError:
            return "Không thể đọc dữ liệu giao dịch tổng hợp cho kỳ này."
        previous = None
        extra_text = ""
        if arguments.compare_previous and arguments.group_by is None:
            prev_start, prev_end = previous_period(arguments.period_start, arguments.period_end)
            try:
                prev_result = query(prev_start, prev_end)
            except StaleReadSnapshot as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except (LedgerPeriodNotCovered, SemanticLayerError):
                extra_text = (
                    f" Kỳ trước ({period_label(prev_start, prev_end)}) nằm ngoài dữ liệu hiện có "
                    "nên mình chưa so sánh được."
                )
            else:
                previous = (prev_start, prev_end, prev_result.value)
        groups = (
            [(group.key, group.value) for group in result.groups]
            if (arguments.breakdown or arguments.group_by == "month") and result.groups is not None
            else None
        )
        return fallback_note + metric_answer_text(arguments, result.value, previous=previous, groups=groups) + extra_text

    def _balance_forecast_text(intent: TextIntent, session: Row, as_of: date) -> str:
        """Projected balance on a date, with the synthetic uncertainty band."""
        horizon = intent.horizon_date
        if horizon is None or intent.invalid_fields or horizon < as_of:
            return "Bạn muốn xem số dư dự kiến đến ngày nào? Hãy nêu một ngày từ ngày hồ sơ trở đi."
        result = forecast_cashflow_route(ForecastCashflowRequest(horizon_date=horizon), session)
        points = [point for point in result["series"] if point["date"] <= horizon.isoformat()]
        if not points:
            return "Mình chưa có điểm dự báo nào cho ngày này."
        point = points[-1]
        return (
            f"Theo các khoản thu chi trong hồ sơ, số dư dự kiến đến {horizon.isoformat()} khoảng "
            f"{point['median_vnd']:,} VND (dải giả lập từ {point['p10_vnd']:,} đến "
            f"{point['p90_vnd']:,} VND). Đây là ước tính, không phải số dư thật."
        )

    def _spending_forecast_text(intent: TextIntent, session: Row, profile: dict[str, Any]) -> str:
        """Monthly income/expense forecast from the ledger baseline."""
        try:
            with db() as connection:
                read_context = bind_authenticated_read_context(
                    connection,
                    authenticated_session_id=session.id,
                    expected_snapshot_id=profile["snapshot_id"],
                )
                forecast = ReadToolRegistry(read_context).execute(ReadToolRegistry.MONTHLY_FORECAST, {})
        except StaleReadSnapshot as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (LedgerDatasetNotFoundError, LedgerDatasetNotFound):
            return "Phiên này không có lịch sử giao dịch tổng hợp nên mình chưa dự báo được."
        except (InsufficientLedgerHistoryError, LedgerForecastError):
            return "Lịch sử giao dịch chưa đủ ba tháng trọn vẹn nên mình chưa dự báo được."
        assert isinstance(forecast, MonthlyForecastReadResult)
        year, month = forecast.forecast_month.split("-")
        label = f"{month}/{year}"
        training = ", ".join(
            f"{value.split('-')[1]}/{value.split('-')[0]}" for value in forecast.provenance.training_months
        )
        prefix = ""
        if intent.period is not None and intent.period != forecast.forecast_month:
            prefix = f"Mình chỉ có dự báo cho tháng {label}. "
        return (
            f"{prefix}Dự báo tháng {label}, lấy trung vị ba tháng {training} của dữ liệu giao dịch "
            f"tổng hợp mô phỏng: thu nhập khoảng {forecast.predicted_income_vnd:,} VND, chi tiêu khoảng "
            f"{forecast.predicted_expense_vnd:,} VND, còn dư khoảng {forecast.predicted_net_vnd:,} VND."
        )

    def _goal_advice_text(arguments: GoalAdviceArguments, session: Row, profile: dict[str, Any]) -> str:
        """Review funding one goal from the profile context, latest-month spending and the forecast."""
        if arguments.amount_vnd is None:
            return (
                "Để đánh giá dòng tiền cho mục tiêu này mình cần biết số tiền cần có (giá món định mua hoặc khoản "
                "muốn gom), hoặc một khoảng ngân sách. Bạn cho mình con số đó nhé; mình chưa tạo bản nháp hay mục tiêu nào."
            )
        with db() as connection:
            context = build_profile_context(connection, session.id, profile)
        if context is None:
            return "Phiên này chưa có đủ thông tin hộ gia đình và dòng tiền để mình đánh giá mục tiêu."
        assessment = context["assessment"]
        latest = _latest_covered_month(session)
        category_spend: dict[str, int] | None = None
        if latest is not None:
            try:
                spend = _read_registry_metric(
                    session,
                    profile,
                    {
                        "metric": "actual_expense",
                        "source": "ledger",
                        "period": f"{latest[0].isoformat()}:{latest[1].isoformat()}",
                        "metric_version": "v1",
                        "group_by": "category",
                    },
                )
                category_spend = {group.key: int(group.value) for group in spend.groups or ()}
            except StaleReadSnapshot as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except (LedgerDatasetNotFound, LedgerPeriodNotCovered, SemanticLayerError):
                category_spend = None
        forecast_net: int | None = None
        forecast_month: str | None = None
        try:
            with db() as connection:
                read_context = bind_authenticated_read_context(
                    connection,
                    authenticated_session_id=session.id,
                    expected_snapshot_id=profile["snapshot_id"],
                )
                forecast = ReadToolRegistry(read_context).execute(ReadToolRegistry.MONTHLY_FORECAST, {})
            assert isinstance(forecast, MonthlyForecastReadResult)
            forecast_net, forecast_month = forecast.predicted_net_vnd, forecast.forecast_month
        except StaleReadSnapshot as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (
            LedgerDatasetNotFoundError,
            LedgerDatasetNotFound,
            InsufficientLedgerHistoryError,
            LedgerForecastError,
        ):
            pass
        brief = goal_funding_brief(
            GoalAdviceInput(
                goal_vnd=arguments.amount_vnd,
                target_months=arguments.target_months,
                balance_vnd=profile["balance_vnd"],
                reserve_vnd=profile["reserve_vnd"],
                income_basis_vnd=assessment["monthly_income_basis_vnd"],
                expense_basis_vnd=assessment["monthly_expense_basis_vnd"],
                unrecorded_debt_payment_vnd=sum(
                    item["monthly_payment_vnd"]
                    for item in context["debts"]
                    if item["recorded_in_ledger_category"] is None
                ),
                reserve_gap_vnd=assessment["reserve_gap_vnd"],
                forecast_net_vnd=forecast_net,
                category_spend_vnd=category_spend,
            )
        )
        return goal_advice_text(
            brief,
            context,
            latest_month=latest,
            category_spend=category_spend,
            forecast_month=forecast_month,
            rejected_target_months=arguments.rejected_target_months,
        )

    def _ask_model_json(system: str, user: str) -> dict[str, Any] | None:
        if intent_interpreter is None or not llm_call_limiter.allow("global"):
            return None
        return intent_interpreter.complete(system, user)

    def _fact_rows(facts: FactSet) -> list[ToolFact]:
        return [ToolFact(fact.label, fact.kind, fact.value) for fact in facts]

    def _read_loop_turn(user_text: str, session: Row, profile: dict[str, Any], *, turn_id: int, as_of: date) -> LoopOutcome:
        """Let the model choose a few read-only tools for a question no typed route understood."""
        snapshot_id = profile["snapshot_id"]
        with db() as connection:
            months = tuple(key for key, _, _ in monthly_flow_series(connection, session.id))

        def profile_summary(_args: dict[str, Any]) -> list[ToolFact]:
            with db() as connection:
                context = build_profile_context(connection, session.id, profile)
            if context is None:
                raise ToolNoData
            return _fact_rows(profile_facts(context, snapshot_id=snapshot_id, turn_id=turn_id))

        def cashflow(_args: dict[str, Any]) -> list[ToolFact]:
            with db() as connection:
                stability = cashflow_stability(monthly_flow_series(connection, session.id))
            if stability["verdict"] == "insufficient_data":
                raise ToolNoData
            return _fact_rows(cashflow_facts(stability, snapshot_id=snapshot_id, turn_id=turn_id))

        def monthly_metric(args: dict[str, Any]) -> list[ToolFact]:
            if args["month"] is None:
                bounds = _latest_covered_month(session)
                if bounds is None:
                    raise ToolNoData
            elif args["month"] in months:
                bounds = month_bounds(int(args["month"][:4]), int(args["month"][5:]))
            else:
                raise ToolNoData
            metric = args["metric"]
            call: dict[str, Any] = {
                "metric": metric,
                "source": "ledger",
                "period": f"{bounds[0].isoformat()}:{bounds[1].isoformat()}",
                "metric_version": "v2" if metric == "savings_rate" else "v1",
            }
            if args["category"] is not None:
                call["filters"] = {"category": args["category"]}
            if args["breakdown"]:
                call["group_by"] = "category"
            try:
                result = _read_registry_metric(session, profile, call)
            except StaleReadSnapshot as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except (
                LedgerPeriodNotCovered,
                LedgerDatasetNotFound,
                SemanticLayerError,
                InvalidReadToolArguments,
            ) as exc:
                raise ToolNoData from exc
            period = period_label(*bounds)
            subject = f"{METRIC_LABELS[metric]} {period}"
            if args["category"] is not None:
                subject += f" cho {CATEGORY_LABELS.get(args['category'], args['category'])}"
            if result.value is None:
                raise ToolNoData
            if metric == "savings_rate":
                rows = [ToolFact(f"tỷ lệ tiết kiệm {period}", "ratio", Decimal(str(result.value)))]
            elif metric == "net_cashflow" and result.value < 0:
                rows = [ToolFact(f"mức chi vượt thu {period}", "money_vnd", -int(result.value))]
            else:
                rows = [ToolFact(subject, "money_vnd", int(result.value))]
            if args["breakdown"] and result.groups:
                top = sorted(result.groups, key=lambda group: -group.value)[:3]
                rows.extend(
                    ToolFact(
                        f"{METRIC_LABELS[metric]} {CATEGORY_LABELS.get(group.key, group.key)} {period}",
                        "money_vnd",
                        int(group.value),
                    )
                    for group in top
                )
            return rows

        return run_read_loop(
            user_text,
            ask=_ask_model_json,
            tools={
                "profile_summary": profile_summary,
                "cashflow_stability": cashflow,
                "monthly_metric": monthly_metric,
            },
            months=months,
            snapshot_id=snapshot_id,
            turn_id=turn_id,
            as_of=as_of,
        )

    def _profile_overview_turn_text(
        intent: TextIntent, session: Row, profile: dict[str, Any], *, user_text: str, turn_id: int, as_of: date
    ) -> str:
        """Answer from the server-derived profile context; the model computes nothing."""
        if intent.focus == "funds":
            return profile_funds_text(profile)
        if intent.focus == "cashflow":
            with db() as connection:
                series = monthly_flow_series(connection, session.id)
            # The model only phrases the server's figures; the guard falls back to the fixed template.
            return cashflow_reply(
                cashflow_stability(series),
                user_text=user_text,
                snapshot_id=profile["snapshot_id"],
                turn_id=turn_id,
                as_of=as_of,
                ask=_ask_model_json,
            )
        with db() as connection:
            context = build_profile_context(connection, session.id, profile)
        if context is None:
            return "Phiên này chưa có thông tin hộ gia đình, nợ hay tài sản để mình đánh giá."
        if intent.focus in (None, "overview", "risk"):
            # A question about the whole picture: the model picks what matters for this question from
            # server facts; the guard falls back to the fixed review.
            return profile_overview_reply(
                context,
                intent.focus,
                user_text=user_text,
                snapshot_id=profile["snapshot_id"],
                turn_id=turn_id,
                as_of=as_of,
                ask=_ask_model_json,
            )
        return profile_overview_text(context, intent.focus)

    def _counterparty_turn_text(intent: TextIntent, session: Row, profile: dict[str, Any]) -> str:
        """Rank who received (or paid) the most, through the typed semantic query."""
        arguments = intent.counterparty or CounterpartyArguments()
        latest = _latest_covered_month(session)
        if latest is None:
            return "Phiên này không có lịch sử giao dịch tổng hợp nên mình chưa xếp hạng được bên nhận."
        recent = (shift_month(latest[0], -2), latest[1])
        start, end = arguments.period_start, arguments.period_end
        note = ""
        if start is None or end is None:
            start, end = recent
            note = f"Bạn chưa nói rõ kỳ nên mình lấy ba tháng gần nhất có dữ liệu ({period_label(start, end)}). "

        def run(first: date, last: date) -> dict[str, Any]:
            query = SemanticQuery(
                operation="top_counterparties",
                start_date=first.isoformat(),
                end_date=last.isoformat(),
                direction=arguments.direction,
                category=arguments.category,
                limit=5,
            )
            with db() as connection:
                return execute_semantic_query(connection, session.id, profile["snapshot_id"], query)

        try:
            try:
                result = run(start, end)
            except LedgerPeriodNotCovered as exc:
                if exc.requested_start <= exc.covered_end:
                    raise
                start, end = recent
                note = (
                    f"Dữ liệu mình có chỉ đến {exc.covered_end.strftime('%d/%m/%Y')} nên mình lấy ba "
                    f"tháng gần nhất ({period_label(start, end)}). "
                )
                result = run(start, end)
        except StaleReadSnapshot as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except LedgerDatasetNotFound:
            return "Phiên này không có lịch sử giao dịch tổng hợp nên mình chưa xếp hạng được bên nhận."
        except LedgerPeriodNotCovered as exc:
            return (
                "Kỳ bạn hỏi nằm ngoài phạm vi dữ liệu giao dịch tổng hợp hiện có "
                f"({exc.covered_start.isoformat()} đến {exc.covered_end.isoformat()})."
            )
        except ValueError:
            return "Mình chưa xếp hạng được bên nhận cho kỳ hoặc danh mục này."
        return counterparty_answer_text(result, label=period_label(start, end), note=note)

    def _profile_text(profile: dict[str, Any]) -> str:
        """Read the current profile back; every figure is copied from the snapshot."""
        text = (
            f"Hồ sơ ngày {profile['as_of']}: số dư {profile['balance_vnd']:,} VND, quỹ dự trữ "
            f"{profile['reserve_vnd']:,} VND."
        )
        items = profile.get("items") or []
        if items:
            listed = "; ".join(
                f"{'thu' if item['kind'] == 'income' else 'chi'} {item['label']} {item['amount_vnd']:,} VND"
                f"{' mỗi tháng' if item.get('recurrence') == 'monthly' else ''}"
                for item in items
            )
            text += f" Các khoản thu chi: {listed}."
        goals = profile.get("goals") or []
        if goals:
            listed = "; ".join(
                f"{goal['name']} (đã có {goal['funded_vnd']:,}/{goal['target_vnd']:,} VND, hạn {goal['deadline']})"
                for goal in goals
            )
            text += f" Mục tiêu: {listed}."
        else:
            text += " Chưa có mục tiêu nào."
        return text

    def _compare_payment_turn(
        intent: TextIntent,
        session: Row,
        profile: dict[str, Any],
        turn_id: int,
        as_of: date,
        user_text: str,
        frame_assumed: tuple[str, ...] = (),
    ) -> tuple[str, list[dict[str, Any]]]:
        """Simulate each payment option for one purchase and compare the stored scenarios."""
        inputs, missing = resolve_compare_inputs(intent, as_of=as_of)
        if inputs is None:
            if "options" in missing or "defer_date" in missing:
                return compare_missing_text(missing), []
            # Ask one thing at a time; the frame keeps what was already said.
            return next_purchase_question(missing) + " Mình chưa mô phỏng gì.", []
        echo = compare_inputs_text(inputs) + assumptions_text(
            _purchase_from_compare_inputs(inputs), frame_assumed
        )
        scenario_ids: list[str] = []
        for option in inputs.options:
            scenario, invalid_reason = _simulate_for_turn(compare_request_data(inputs, option), session)
            if scenario is None:
                return (
                    echo + f"Mình chưa mô phỏng được vì dữ kiện chưa hợp lệ: {invalid_reason}. "
                    "Bạn kiểm tra lại số tiền và các ngày giúp mình. Mình chưa tạo bản nháp nào.",
                    [],
                )
            if scenario["snapshot_id"] != profile["snapshot_id"]:
                raise HTTPException(
                    status_code=409,
                    detail="snapshot changed before simulation; retry with current profile",
                )
            scenario_ids.append(scenario["scenario_id"])
        comparison = compare_options(
            CompareOptionsRequest(scenario_ids=scenario_ids, horizon_date=inputs.horizon_date), session
        )
        event = UiEvent(
            schema_version=1,
            session_id=session.id,
            turn_id=turn_id,
            tool_call_id=str(uuid4()),
            snapshot_id=profile["snapshot_id"],
            type="ui.comparison",
            payload=comparison,
        )
        if not accept_event(
            event, session_id=session.id, active_turn=turn_id, snapshot_id=profile["snapshot_id"]
        ):
            raise HTTPException(status_code=409, detail="generated UI event is stale")
        result_inputs = _compare_inputs_from_result(inputs, comparison)
        facts, _ = _comparison_fact_set(comparison, turn_id)
        fallback = (
            compare_inputs_text(result_inputs)
            + assumptions_text(_purchase_from_compare_inputs(result_inputs), frame_assumed)
            + compare_result_text(comparison["options"])
        )
        assistant_text = _compose_template_reply(
            fallback, facts, user_text=user_text, as_of=as_of
        )
        return assistant_text, [asdict(event)]

    def _proactive_purchase_advice(
        amount_vnd: int,
        session: Row,
        profile: dict[str, Any],
        turn_id: int,
        as_of: date,
        user_text: str,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Compare safe defaults so a budget question receives advice, not a form."""
        inputs = CompareInputs(
            options=("cash", "installment"),
            amount_vnd=amount_vnd,
            purchase_date=as_of,
            horizon_date=_add_months(as_of, 6),
            term_months=6,
            total_fees_vnd=0,
            first_due_date=_add_months(as_of, 1),
            defer_date=None,
            assumed=(),
        )
        scenario_ids: list[str] = []
        for option in inputs.options:
            scenario, invalid_reason = _simulate_for_turn(compare_request_data(inputs, option), session)
            if scenario is None:
                return f"Mình chưa thể đưa ra phương án an toàn: {invalid_reason}. Chưa tạo bản nháp nào.", []
            if scenario["snapshot_id"] != profile["snapshot_id"]:
                raise HTTPException(status_code=409, detail="snapshot changed before purchase advice")
            scenario_ids.append(scenario["scenario_id"])
        comparison = compare_options(
            CompareOptionsRequest(scenario_ids=scenario_ids, horizon_date=inputs.horizon_date), session
        )
        event = UiEvent(
            schema_version=1,
            session_id=session.id,
            turn_id=turn_id,
            tool_call_id=str(uuid4()),
            snapshot_id=profile["snapshot_id"],
            type="ui.comparison",
            payload=comparison,
        )
        if not accept_event(
            event, session_id=session.id, active_turn=turn_id, snapshot_id=profile["snapshot_id"]
        ):
            raise HTTPException(status_code=409, detail="generated UI event is stale")
        facts, references = _comparison_fact_set(comparison, turn_id)
        cash_index = next(
            index
            for index, option in enumerate(comparison["options"])
            if option["result"]["payment_type"] == "cash"
        )
        installment_index = next(
            index
            for index, option in enumerate(comparison["options"])
            if option["result"]["payment_type"] == "installment"
        )
        def fact_text(key: str) -> str:
            return render(facts[references[key]], "text", as_of)
        intro = (
            f"Với ngân sách {fact_text(f'option.{cash_index}.result.amount_vnd')}, mình đã tự so sánh "
            "hai phương án theo hồ sơ hiện tại. "
            f"Giả định minh bạch: mua hôm nay "
            f"({fact_text(f'option.{installment_index}.assumptions.purchase_date')}), trả góp "
            f"{fact_text(f'option.{installment_index}.assumptions.term_months')} tháng, phí "
            f"{fact_text(f'option.{installment_index}.result.fees_vnd')}, kỳ đầu "
            f"{fact_text(f'option.{installment_index}.assumptions.first_due_date')}, và xem dòng tiền đến "
            f"{fact_text('horizon_date')}. "
        )
        outro = (
            f"Bạn có thể đổi giả định bằng câu tự nhiên, ví dụ: “so sánh trả góp 12 tháng, phí "
            f"{format_vnd(300_000, channel='text')}”; "
            "mình chưa tạo bản nháp hay lưu kế hoạch nào."
        )
        fallback = intro + compare_result_text(comparison["options"]) + " " + outro
        assistant_text = _compose_template_reply(
            fallback, facts, user_text=user_text, as_of=as_of
        )
        return assistant_text, [asdict(event)]

    def _agent_memory_key(session_id: str, conversation_id: str | None = None) -> str:
        """Keep saved-chat frames/options separate while `/agent/turns` stays session-scoped."""
        return f"{session_id}:conversation:{conversation_id}" if conversation_id else session_id

    def _remember_result_options(
        result: dict[str, Any], version: int, *, memory_key: str | None = None
    ) -> None:
        owner_key = memory_key or result["session_id"]
        if any(event["type"] == "ui.draft" for event in result["events"]):
            shown_options.save(
                owner_key,
                ShownOptions(result["snapshot_id"], version, result["turn_id"], (), None),
            )
            return
        for event in result["events"]:
            payload = event["payload"]
            if event["type"] == "ui.comparison":
                ids = tuple(option["scenario_id"] for option in payload["options"])
                horizon = payload["horizon_date"]
            elif event["type"] == "ui.cashflow" and payload.get("source") == "simulate_purchase":
                ids = (payload["scenario"]["scenario_id"],)
                horizon = None
            else:
                continue
            workflow = (
                (result["workflow_id"], result["workflow_revision"]) if result["workflow_id"] else None
            )
            shown_options.save(
                owner_key,
                ShownOptions(result["snapshot_id"], version, result["turn_id"], ids, horizon, workflow),
            )

    def _purchase_option_reference(
        request: OptionRequest, session: Row, profile: dict[str, Any], turn_id: int,
        *, memory_key: str | None = None,
    ) -> dict[str, Any]:
        snapshot_id = profile["snapshot_id"]
        version = profile["version"]
        owner_key = memory_key or session.id

        def reply(text: str, events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
            return {
                "schema_version": 1, "session_id": session.id, "turn_id": turn_id,
                "snapshot_id": snapshot_id, "assistant_text": text, "events": events or [],
                "workflow_id": None, "workflow_revision": None, "workflow": None,
            }

        options = shown_options.get(owner_key, snapshot_id, version)
        if options is None or not options.scenario_ids:
            return reply("Mình chưa có phương án hiện hành cho hồ sơ này. Bạn hãy mô phỏng trước nhé.")
        if request.action == "compare":
            if len(options.scenario_ids) != 2 or options.horizon_date is None:
                return reply("Bạn hãy tạo hai phương án có cùng mốc thời gian để so sánh.")
            comparison = compare_options(
                CompareOptionsRequest(
                    scenario_ids=list(options.scenario_ids), horizon_date=date.fromisoformat(options.horizon_date)
                ),
                session,
            )
            event = _planning_event(
                session_id=session.id, turn_id=turn_id, snapshot_id=snapshot_id,
                event_type="ui.comparison", payload=comparison,
            )
            return reply(compare_result_text(comparison["options"]), [event])
        number = option_number(request, options)
        if number is None:
            return reply("Bạn muốn nói đến phương án số mấy trong kết quả hiện hành?")
        with db() as connection:
            try:
                scenario = get_scenario(
                    connection, session_id=session.id, scenario_id=options.scenario_ids[number - 1]
                )
            except ScenarioNotFound:
                return reply("Phương án này không còn hiện hành. Bạn hãy mô phỏng lại nhé.")
        if scenario.kind != "purchase" or (scenario.snapshot_id, scenario.base_version) != (snapshot_id, version):
            return reply("Hồ sơ đã thay đổi. Bạn hãy mô phỏng lại phương án này nhé.")
        if request.action == "choose":
            if not shown_options.claim(owner_key, options, turn_id):
                return reply("Kết quả đã thay đổi. Bạn hãy chọn lại phương án trên kết quả hiện hành.")
            draft = create_plan_draft(
                PlanDraftRequest(
                    scenario_id=scenario.scenario_id, base_snapshot_id=snapshot_id, base_version=version
                ),
                session,
            )
            event = _planning_event(
                session_id=session.id, turn_id=turn_id, snapshot_id=snapshot_id,
                event_type="ui.draft", payload=draft,
            )
            return reply(
                f"Đã tạo bản nháp cho phương án {number}. Bạn xem lại và xác nhận trên màn hình nhé.",
                [event],
            )
        shown_options.save(owner_key, replace(options, turn_id=turn_id, focused=number))
        result = scenario.result
        label = PAYMENT_LABELS[result["payment_type"]]
        horizon = format_date(date.fromisoformat(scenario.assumptions["horizon_date"]), channel="text")
        return reply(
            f"Phương án {number}, {label}, tính đến {horizon}. "
            f"Số dư thấp nhất là {format_vnd(result['minimum_balance_vnd'], channel='text')}. "
            f"Phần thiếu so với quỹ dự phòng là {format_vnd(result['reserve_shortfall_vnd'], channel='text')}."
        )

    @app.post("/agent/turns")
    def agent_text_turn(
        body: AgentTurnRequest, session: Annotated[Row, Depends(current_session)]
    ):
        """Route one authenticated turn and replay a completed request when possible."""
        with db() as connection:
            profile = _load_profile(connection, session.id)
        if body.snapshot_id != profile["snapshot_id"]:
            raise HTTPException(
                status_code=409,
                detail="snapshot_id is stale; refetch GET /profile and retry",
            )

        request_id = body.request_id
        if request_id is not None:
            replay = turn_replay.begin(
                session.id, request_id, body.model_dump_json(), profile["version"]
            )
            if replay is not None:
                _assert_agent_result_current(session.id, profile, body, replay)
                return replay

        receipt = None
        try:
            result = _execute_agent_turn(body, session, profile)
            receipt = result
            return result
        finally:
            if request_id is not None:
                turn_replay.finish(session.id, request_id, receipt)

    def _execute_agent_turn(
        body: AgentTurnRequest,
        session: Row,
        profile: dict[str, Any],
        *,
        memory_key: str | None = None,
        remember_speech: bool = True,
        rate_limit_checked: bool = False,
    ) -> dict[str, Any]:
        if not rate_limit_checked and not agent_turn_limiter.allow(session.id):
            raise HTTPException(status_code=429, detail="too many agent turns; slow down")
        result = _run_agent_turn(body, session, profile, memory_key=memory_key)
        _assert_agent_result_current(session.id, profile, body, result)
        _remember_result_options(result, profile["version"], memory_key=memory_key)
        if remember_speech and voice_worker is not None:
            speech_turns.remember(result, profile["version"])
        return result

    def _assert_agent_result_current(
        session_id: str,
        profile: dict[str, Any],
        body: AgentTurnRequest,
        result: dict[str, Any] | None = None,
    ) -> None:
        output_workflow = result["workflow"] if result is not None else None
        workflow_id = result["workflow_id"] if output_workflow else body.workflow_id
        revision = result["workflow_revision"] if output_workflow else body.workflow_revision
        with db() as connection:
            _assert_planning_pin(
                connection,
                session_id=session_id,
                snapshot_id=profile["snapshot_id"],
                base_version=profile["version"],
            )
            if workflow_id is not None:
                workflow = get_agent_workflow(connection, session_id=session_id)
                if (
                    workflow is None
                    or workflow.workflow_id != workflow_id
                    or workflow.revision != revision
                    or workflow.snapshot_id != profile["snapshot_id"]
                    or workflow.base_version != profile["version"]
                    or (output_workflow and workflow.status != output_workflow["status"])
                ):
                    raise HTTPException(409, "workflow changed while processing the turn")

    core_registry_cache: list[Any] = []

    def _core_registry() -> Any:
        """The tool runtime, imported lazily so the app still starts while it is missing."""
        if agent_tool_registry is not _INTERPRETER_FROM_ENV:
            return agent_tool_registry
        if not core_registry_cache:
            try:
                from .agent.tools.registry import default_registry

                core_registry_cache.append(default_registry())
            except Exception:  # noqa: BLE001 - a missing or broken runtime keeps the typed flows
                core_registry_cache.append(None)
        return core_registry_cache[0]

    def _core_enabled() -> bool:
        return (
            os.environ.get("FINTWIN_AGENT_CORE", "").strip().lower() in _TRUE_VALUES
            and agent_core_client is not None
            and _core_registry() is not None
        )

    def _core_history(session: Row, context_key: str) -> list[dict[str, str]]:
        prefix = f"{session.id}:conversation:"
        if not context_key.startswith(prefix):
            return []
        with db() as connection:
            rows = connection.execute(
                select(conversation_messages.c.role, conversation_messages.c.text)
                .where(
                    conversation_messages.c.session_id == session.id,
                    conversation_messages.c.conversation_id == context_key[len(prefix):],
                )
                .order_by(conversation_messages.c.sequence.desc())
                .limit(10)
            ).all()
        return [{"role": row.role, "text": row.text} for row in reversed(rows)]

    def _agent_core_turn(
        body: AgentTurnRequest,
        session: Row,
        profile: dict[str, Any],
        turn_id: int,
        context_key: str,
        forced: list[TextIntent] | None = None,
        *,
        image_document: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Answer with the core, dispatching validated handoff slots to typed flows."""
        image_ready = image_document is not None and agent_core_client is not None and _core_registry() is not None
        if body.workflow_id is not None or not (_core_enabled() or image_ready):
            return None
        registry = _core_registry()
        snapshot_id, base_version = profile["snapshot_id"], profile["version"]
        if purchase_frames.get(context_key, snapshot_id=snapshot_id, base_version=base_version) is not None:
            return None
        with db() as connection:
            workflow = get_agent_workflow(connection, session_id=session.id)
            months = tuple(key for key, _, _ in monthly_flow_series(connection, session.id))
        if (
            workflow is not None
            and workflow.status != "completed"
            and workflow.snapshot_id == snapshot_id
            and workflow.base_version == base_version
        ):
            return None
        try:
            cleaned = clean_agent_input(body.input_text)
        except InputRejected as exc:
            raise HTTPException(status_code=422, detail=f"input_text rejected: {exc.reason}") from exc
        # A named year outside the ledger is answered with the covered range, never by a model draft:
        # for a money question, or a short follow-up in a conversation that already has a topic.
        if named_year(cleaned.text) is not None and (
            money_period_question(cleaned.text)
            or topic_store.get(context_key, snapshot_id=snapshot_id, base_version=base_version) is not None
        ):
            year_reply = _named_year_reply(cleaned.text, session)
            if year_reply is not None:
                return {
                    "schema_version": 1, "session_id": session.id, "turn_id": turn_id,
                    "snapshot_id": snapshot_id, "assistant_text": year_reply,
                    "events": [], "workflow_id": None, "workflow_revision": None, "workflow": None,
                }
        if not llm_call_limiter.allow("global"):
            return None
        as_of = date.fromisoformat(profile["as_of"])

        def context_for(prior_facts: Any) -> ToolContext:
            return ToolContext(
                connection_factory=db,
                session_id=session.id,
                snapshot_id=snapshot_id,
                base_version=base_version,
                as_of=as_of,
                user_text=cleaned.text,
                prior_facts=dict(prior_facts),
            )

        try:
            outcome = run_agent_core(
                cleaned.text,
                client=agent_core_client,
                registry=registry,
                tool_context_factory=context_for,
                history=_core_history(session, context_key),
                context_info=ContextInfo(
                    months=months,
                    goal_names=tuple(goal["name"] for goal in profile["goals"]),
                    topic=(
                        topic_line(known)
                        if (known := topic_store.get(context_key, snapshot_id=snapshot_id, base_version=base_version))
                        is not None
                        else None
                    ),
                ),
                snapshot_id=snapshot_id,
                turn_id=turn_id,
                as_of=as_of,
                show_values=os.environ.get("FINTWIN_AGENT_SHOW_VALUES", "1").strip().lower()
                not in {"0", "false", "no", "off"},
                initial_facts=image_facts(image_document) if image_document is not None else (),
            )
        except InputRejected as exc:
            raise HTTPException(status_code=422, detail=f"input_text rejected: {exc.reason}") from exc
        except Exception:  # noqa: BLE001 - the core never takes a turn down; typed flows answer
            return None
        if outcome.handoff_flow is not None:
            if image_document is not None:
                return None
            return _dispatch_handoff(outcome, body, session, profile, turn_id, context_key, forced)
        if outcome.text is None:
            return None
        if outcome.topic is not None:
            topic_store.save(context_key, outcome.topic, snapshot_id=snapshot_id, base_version=base_version)
        return {
            "schema_version": 1, "session_id": session.id, "turn_id": turn_id,
            "snapshot_id": snapshot_id, "assistant_text": outcome.text,
            "events": [], "workflow_id": None, "workflow_revision": None, "workflow": None,
        }

    def _dispatch_handoff(
        outcome: CoreOutcome,
        body: AgentTurnRequest,
        session: Row,
        profile: dict[str, Any],
        turn_id: int,
        context_key: str,
        forced: list[TextIntent] | None,
    ) -> dict[str, Any] | None:
        """Run the typed flow the core chose, with its validated slots; None falls back to the rules.

        Nothing is written here. planning opens a workflow, purchase_draft goes through the legacy
        purchase branch (simulation, pending draft, UI confirm), the other two only point the UI at
        its editor.
        """
        slots = outcome.handoff_slots

        def slot_date(name: str) -> date | None:
            value = slots.get(name)
            return date.fromisoformat(value) if isinstance(value, str) else None

        def envelope(text: str) -> dict[str, Any]:
            return {
                "schema_version": 1, "session_id": session.id, "turn_id": turn_id,
                "snapshot_id": profile["snapshot_id"], "assistant_text": text,
                "events": [], "workflow_id": None, "workflow_revision": None, "workflow": None,
            }

        flow = outcome.handoff_flow
        if flow == "planning":
            goal_name = slots.get("goal_name")
            hints = PlanningHints(
                goal_name=goal_name if isinstance(goal_name, str) else None,
                horizon_date=slot_date("horizon_date"),
                draft_option=None,
            )
            response = _agent_planning_turn(body, session, profile, turn_id, start_hints=hints)
            if response is not None:
                purchase_frames.tick(context_key)
            return response
        # Without an amount slot the rule parser may still read the text; it is the established reader.
        if flow == "purchase_draft" and forced is not None and isinstance(slots.get("amount_vnd"), int):
            amount, fees, term = slots.get("amount_vnd"), slots.get("total_fees_vnd"), slots.get("term_months")
            payment = slots.get("payment_type")
            forced.append(
                TextIntent(
                    kind="purchase",
                    create_draft=True,
                    purchase=PurchaseArguments(
                        amount_vnd=amount if isinstance(amount, int) else None,
                        payment_type=payment if payment in ("cash", "installment", "defer") else None,  # type: ignore[arg-type]
                        purchase_date=slot_date("purchase_date"),
                        horizon_date=slot_date("horizon_date"),
                        term_months=term if isinstance(term, int) else None,
                        total_fees_vnd=fees if isinstance(fees, int) else None,
                        first_due_date=slot_date("first_due_date"),
                    ),
                )
            )
            return None
        if flow in ("profile_edit", "bill_split"):
            return envelope(ui_only_text(flow))
        return None

    def _run_agent_turn(
        body: AgentTurnRequest, session: Row, profile: dict[str, Any], *, memory_key: str | None = None
    ) -> dict[str, Any]:
        turn_id = _next_turn_id(session.id)
        context_key = memory_key or session.id
        forced: list[TextIntent] = []
        core_result = _agent_core_turn(body, session, profile, turn_id, context_key, forced)
        if core_result is not None:
            return core_result
        forced_intent = forced[0] if forced else None
        folded_text = _fold(body.input_text)
        stated_amounts = [value for value, _ in _amounts(body.input_text) if value is not None]
        # A stated balance is "tôi có <số tiền>"; "của tôi có chịu nổi không" or "mình có gánh nổi không"
        # ask about the person's cashflow and must reach the language understanding instead.
        explicit_balance_claim = bool(
            re.search(
                r"(?<!cua )(?:toi|minh|hien) co (?:\d|mot|hai|ba|bon|nam|sau|bay|tam|chin|muoi|tram|nghin|ngan|trieu|ty|ti|nua|khoang)"
                r"|so du cua toi ",
                folded_text,
            )
        ) and not any(
            cue in folded_text for cue in ("co the chi", "co the tieu", "co the mua", "co the tra", "mua ")
        )
        if len(stated_amounts) == 1 and explicit_balance_claim and forced_intent is None:
            return {
                "schema_version": 1, "session_id": session.id, "turn_id": turn_id,
                "snapshot_id": profile["snapshot_id"],
                "assistant_text": (
                    f"Mình hiểu {format_vnd(stated_amounts[0], channel='text')} là số dư bạn vừa nêu, "
                    "không phải giá món mua. Các phép tính tài chính dùng số dư đã xác nhận trong hồ sơ. "
                    "Bạn muốn xem theo hồ sơ hiện tại hay cập nhật số dư trong mục Hồ sơ trước?"
                ),
                "events": [], "workflow_id": None, "workflow_revision": None, "workflow": None,
            }
        as_of = date.fromisoformat(profile["as_of"])
        prefix, separator, question = body.input_text.partition(":")
        semantic_request = bool(separator) and fold_text(prefix.strip()) == "tra cuu"
        if not semantic_request:
            words = body.input_text.split(maxsplit=2)
            if len(words) >= 2 and fold_text(" ".join(words[:2])) == "tra cuu":
                semantic_request = True
                question = words[2] if len(words) == 3 else ""
        natural_count = not semantic_request and asks_transaction_count(body.input_text)
        semantic_request = semantic_request or natural_count
        if forced_intent is not None:
            semantic_request = natural_count = False
        if not semantic_request and body.workflow_id is None and forced_intent is None:
            option_request = parse_option_request(body.input_text)
            if option_request is not None:
                return _purchase_option_reference(
                    option_request, session, profile, turn_id, memory_key=context_key
                )
        intent = TextIntent(kind="unknown")
        if forced_intent is not None:
            intent = forced_intent  # the core's validated handoff slots; the text is not re-classified
        elif not semantic_request:
            intent = parse_insight_intent(body.input_text, as_of=as_of) or parse_text_intent(
                body.input_text, as_of=as_of
            )
            side_read = intent.kind in (
                "summary", "metric", "historical_expense", "profile",
                "profile_overview", "counterparty_rank", "goal_advice",
                "balance_forecast", "spending_forecast", "greeting",
            )
            if not side_read or (is_planning_start(body.input_text) and intent.kind != "goal_advice"):
                planning_response = _agent_planning_turn(body, session, profile, turn_id)
                if planning_response is not None:
                    purchase_frames.tick(context_key)
                    return planning_response
        if body.workflow_id is not None:
            _assert_agent_result_current(session.id, profile, body)
        # A purchase/compare frame from earlier turns, valid only for this
        # exact profile snapshot and version and outside any workflow.
        frame: PurchaseFrame | None = None
        if not semantic_request and body.workflow_id is None:
            frame = purchase_frames.get(
                context_key, snapshot_id=profile["snapshot_id"], base_version=profile["version"]
            )
        followup: tuple[TextIntent, dict[str, SlotSource]] | None = None
        # A short slot-only follow-up is read by rules without the model. One
        # with dates still goes to the model first, because the rule parser
        # assigns several dates by position.
        if frame is not None and not mentions_date(body.input_text):
            followup = merge_followup_with_sources(
                frame, without_unsupported_rule_amount(intent, body.input_text), body.input_text, as_of
            )
        # Echo purchase inputs whenever they did not come from a confident rule
        # reading (model reading, or a doubtful rule reading kept because the
        # model was unavailable), so a misread amount or date is visible. A
        # follow-up merged with the frame is echoed too: it combines turns.
        confident = (
            semantic_request
            or intent.kind == "greeting"
            or followup is not None
            or rule_is_confident(intent, body.input_text)
            or forced_intent is not None
        )
        echo_purchase_inputs = not confident or followup is not None or forced_intent is not None
        if not confident:
            interpretation = _llm_interpret(
                body.input_text,
                as_of=as_of,
                goal_names=tuple(goal["name"] for goal in profile["goals"]),
                planning_in_progress=False,
            )
            if _llm_starts_planning(intent, interpretation):
                assert interpretation is not None and interpretation.planning is not None
                purchase_frames.tick(context_key)
                return _agent_planning_turn(
                    body, session, profile, turn_id, start_hints=interpretation.planning
                )
            if interpretation is not None and interpretation.intent is not None:
                intent = merge_with_rules(intent, interpretation.intent, body.input_text)
        intent = without_unsupported_rule_amount(intent, body.input_text)
        if followup is None and frame is not None:
            followup = merge_followup_with_sources(frame, intent, body.input_text, as_of)
        frame_sources: dict[str, SlotSource] = {}
        if followup is not None:
            intent, frame_sources = followup
        frame_assumed = tuple(
            field for field in ("term_months", "total_fees_vnd") if frame_sources.get(field) == "default"
        )

        frame_handled = False

        def remember(used: TextIntent, sources: dict[str, SlotSource]) -> None:
            """Keep the slots this turn used; an amount only if a user turn supported it."""
            nonlocal frame_handled
            frame_handled = True
            if used.purchase is not None and used.purchase.amount_vnd is not None:
                supported = {supported_purchase_amount(body.input_text)}
                if frame is not None:
                    supported.add(frame.amount_vnd)
                if used.purchase.amount_vnd not in supported:
                    used = replace(used, purchase=replace(used.purchase, amount_vnd=None))
            saved = frame_from_intent(
                used,
                snapshot_id=profile["snapshot_id"],
                base_version=profile["version"],
                sources=sources,
            )
            if saved is None:
                purchase_frames.tick(context_key)
            else:
                purchase_frames.save(context_key, saved)

        # A stated budget with no payment method is an advice request. Give a
        # profile-backed comparison with explicit assumptions instead of
        # making the person fill a purchase form. Explicit purchase terms and
        # draft requests continue through the validation path below.
        if (
            intent.kind == "purchase"
            and intent.purchase is not None
            and intent.purchase.amount_vnd is not None
            and intent.purchase.payment_type is None
            and not intent.create_draft
        ):
            assistant_text, advice_events = _proactive_purchase_advice(
                intent.purchase.amount_vnd, session, profile, turn_id, as_of, body.input_text
            )
            # Remember the announced defaults so "so sánh trả góp 12 tháng,
            # phí 300 nghìn" can change one assumption and keep the price.
            remember(
                TextIntent(
                    kind="compare_payment",
                    purchase=replace(
                        intent.purchase, payment_type=None, term_months=6, total_fees_vnd=0
                    ),
                    options=("cash", "installment"),
                ),
                {**frame_sources, "term_months": "default", "total_fees_vnd": "default"},
            )
            return {
                "schema_version": 1,
                "session_id": session.id,
                "turn_id": turn_id,
                "snapshot_id": profile["snapshot_id"],
                "assistant_text": assistant_text,
                "events": advice_events,
                "workflow_id": None,
                "workflow_revision": None,
                "workflow": None,
            }

        events: list[dict[str, Any]] = []
        assistant_text: str

        if semantic_request:
            try:
                if natural_count:
                    query = parse_transaction_count(body.input_text, as_of=as_of)
                    if query is not None:
                        answer = {
                            "query": query.model_dump(mode="json", exclude_none=True),
                            "result": semantic_query_route(
                                SemanticQueryRequest(snapshot_id=body.snapshot_id, query=query), session
                            ),
                        }
                    elif (
                        can_plan_transaction_count(body.input_text) and semantic_planner_configured()
                    ):
                        answer = _semantic_ask(
                            body.input_text, body.snapshot_id, session, profile, count_only=True
                        )
                    else:
                        raise HTTPException(
                            status_code=422,
                            detail="Bạn muốn đếm giao dịch trong tháng nào và thuộc danh mục nào, nếu có?",
                        )
                else:
                    answer = _semantic_ask(question.strip(), body.snapshot_id, session, profile)
            except HTTPException as exc:
                if exc.status_code not in (404, 422, 503):
                    raise
                assistant_text = exc.detail
            else:
                assistant_text = _semantic_answer(answer["result"], answer["query"])
        elif intent.kind == "greeting":
            assistant_text = (
                "Chào bạn! Mình có thể giúp xem thu chi, mức chi an toàn, "
                "dự báo hoặc lập kế hoạch tài chính."
            )
        elif intent.kind == "summary":
            horizon_date = intent.horizon_date
            if intent.before_payday:
                salary_dates = (
                    next_cash_item_date(item, as_of)
                    for item in _finance_snapshot(profile).items
                    if item.amount_vnd > 0
                    and fold_text(item.label).strip() in {"salary", "luong", "luong thang", "tien luong"}
                )
                payday = min((day for day in salary_dates if day is not None), default=None)
                if payday is not None and payday > as_of:
                    horizon_date = payday - timedelta(days=1)
            if intent.invalid_fields:
                assistant_text = "Ngày tính đến không hợp lệ. Hãy nêu ngày từ ngày hồ sơ trở đi."
            elif intent.before_payday and horizon_date is None:
                assistant_text = (
                    "Hồ sơ chưa có một kỳ lương tương lai để dùng làm mốc. "
                    "Bạn muốn tính mức chi an toàn đến ngày nào?"
                )
            else:
                horizon_date = horizon_date or as_of
                result = financial_summary(
                    FinancialSummaryRequest(horizon_date=horizon_date), session
                )
                if result["snapshot_id"] != profile["snapshot_id"]:
                    raise HTTPException(
                        status_code=409,
                        detail="snapshot changed while processing the turn; retry with current profile",
                    )
                event = UiEvent(
                    schema_version=1,
                    session_id=session.id,
                    turn_id=turn_id,
                    tool_call_id=str(uuid4()),
                    snapshot_id=profile["snapshot_id"],
                    type="ui.cashflow",
                    payload={
                        "source": "financial_summary",
                        "snapshot_id": result["snapshot_id"],
                        "horizon_date": horizon_date.isoformat(),
                        "reserve_vnd": result["reserve_vnd"],
                        "series": result["series"],
                        "summary": {
                            "as_of": result["as_of"],
                            "balance_vnd": result["balance_vnd"],
                            "available_vnd": result["available_vnd"],
                            "shortfall_vnd": result["shortfall_vnd"],
                            "minimum_balance_vnd": result["minimum_balance_vnd"],
                        },
                    },
                )
                if not accept_event(
                    event,
                    session_id=session.id,
                    active_turn=turn_id,
                    snapshot_id=profile["snapshot_id"],
                ):
                    raise HTTPException(status_code=409, detail="generated UI event is stale")
                events.append(asdict(event))
                facts = FactSet(
                    result["snapshot_id"],
                    turn_id,
                    (
                        Fact("f1", "mức có thể chi an toàn", "money_vnd", result["available_vnd"]),
                        Fact("f2", "quỹ dự trữ", "money_vnd", result["reserve_vnd"]),
                        Fact("f3", "ngày tính đến", "date", horizon_date),
                        Fact("f4", "ngày hồ sơ", "date", date.fromisoformat(result["as_of"])),
                    ),
                )
                when = (
                    f"đến {render(facts['f3'], 'text', as_of)}"
                    if intent.horizon_date or intent.before_payday
                    else f"tại ngày hồ sơ {render(facts['f4'], 'text', as_of)}"
                )
                fallback = (
                    f"Theo phép tính trên hồ sơ hiện tại {when}, mức có thể chi an toàn là "
                    f"{render(facts['f1'], 'text', as_of)}; dự trữ là "
                    f"{render(facts['f2'], 'text', as_of)}."
                )
                assistant_text = _compose_template_reply(
                    fallback, facts, user_text=body.input_text, as_of=as_of
                )
        elif intent.kind in ("historical_expense", "metric"):
            assistant_text = _metric_turn_text(intent, session, profile, body.input_text)
        elif intent.kind == "balance_forecast":
            assistant_text = _balance_forecast_text(intent, session, as_of)
        elif intent.kind == "spending_forecast":
            assistant_text = _spending_forecast_text(intent, session, profile)
        elif intent.kind == "profile":
            assistant_text = _profile_text(profile)
        elif intent.kind == "profile_overview":
            assistant_text = _profile_overview_turn_text(
                intent, session, profile, user_text=body.input_text, turn_id=turn_id, as_of=as_of
            )
        elif intent.kind == "counterparty_rank":
            assistant_text = _counterparty_turn_text(intent, session, profile)
        elif intent.kind == "goal_advice":
            assert intent.advice is not None
            assistant_text = _goal_advice_text(intent.advice, session, profile)
        elif intent.kind == "ui_only":
            assistant_text = ui_only_text(intent.ui_action)
        elif (
            intent.kind in {"unknown", "greeting"}
            and len(stated_amounts) == 1
            and any(cue in folded_text for cue in ("co the chi", "co the tieu", "chi an toan", "tieu an toan"))
        ):
            amount_text = format_vnd(stated_amounts[0], channel="text")
            assistant_text = (
                f"Mình hiểu {amount_text} là khoản bạn đang cân nhắc chi, không phải số dư hiện có. "
                "Bạn muốn kiểm tra mức chi an toàn theo hồ sơ hay mô phỏng một món giá này?"
            )
        elif intent.kind == "compare_payment":
            assert intent.purchase is not None
            assistant_text, compare_events = _compare_payment_turn(
                intent,
                session,
                profile,
                turn_id,
                as_of,
                user_text=body.input_text,
                frame_assumed=frame_assumed,
            )
            events.extend(compare_events)
            remember(intent, frame_sources)
        elif intent.kind == "purchase":
            # Defaults policy: dates the user did not mention are defaulted and
            # announced; amount, term and fees are always asked for.
            stated = intent.purchase
            intent, assumed = apply_purchase_defaults(intent, body.input_text, as_of=as_of)
            assumed = (*assumed, *frame_assumed)
            used_sources: dict[str, SlotSource] = {
                **frame_sources,
                **{field: "default" for field in assumed},
            }
            missing = missing_purchase_fields(intent)
            if missing:
                # One question at a time; the frame keeps the slots said so far.
                # Echo only what was said; defaults are announced with the result.
                understood = (
                    _understood_purchase_text(stated)
                    if stated is not None and stated.amount_vnd is not None
                    else ""
                )
                assistant_text = understood + next_purchase_question(missing, intent.invalid_fields)
                if intent.create_draft:
                    assistant_text += " Mình chưa tạo bản nháp nào."
                remember(intent, used_sources)
            else:
                purchase = intent.purchase
                assert purchase is not None
                purchase_data: dict[str, Any] = {
                    "amount_vnd": purchase.amount_vnd,
                    "payment_type": purchase.payment_type,
                    "purchase_date": purchase.purchase_date,
                    "horizon_date": purchase.horizon_date,
                }
                if purchase.payment_type == "installment":
                    purchase_data.update(
                        term_months=purchase.term_months,
                        total_fees_vnd=purchase.total_fees_vnd,
                        first_due_date=purchase.first_due_date,
                    )
                scenario, invalid_reason = _simulate_for_turn(purchase_data, session)
                if scenario is None:
                    assistant_text = (
                        _understood_purchase_text(purchase)
                        + f"Mình chưa mô phỏng được vì dữ kiện chưa hợp lệ: {invalid_reason}. "
                        "Bạn kiểm tra lại số tiền và các ngày giúp mình. Mình chưa tạo bản nháp nào."
                    )
                else:
                    if scenario["snapshot_id"] != profile["snapshot_id"]:
                        raise HTTPException(
                            status_code=409,
                            detail="snapshot changed before simulation; retry with current profile",
                        )
                    result = scenario["result"]
                    facts = _purchase_fact_set(scenario, turn_id)
                    scenario_purchase = _purchase_from_scenario(scenario)
                    scenario_assumption_note = assumptions_text(scenario_purchase, assumed)
                    cashflow_event = UiEvent(
                        schema_version=1,
                        session_id=session.id,
                        turn_id=turn_id,
                        tool_call_id=str(uuid4()),
                        snapshot_id=profile["snapshot_id"],
                        type="ui.cashflow",
                        payload={
                            "source": "simulate_purchase",
                            "snapshot_id": scenario["snapshot_id"],
                            "reserve_vnd": profile["reserve_vnd"],
                            "series": result["series"],
                            "scenario": {
                                "scenario_id": scenario["scenario_id"],
                                "payment_type": result["payment_type"],
                                "amount_vnd": result["amount_vnd"],
                                "total_cost_vnd": result["total_cost_vnd"],
                                "fees_vnd": result["fees_vnd"],
                                "minimum_balance_vnd": result["minimum_balance_vnd"],
                                "reserve_shortfall_vnd": result["reserve_shortfall_vnd"],
                            },
                        },
                    )
                    if not accept_event(
                        cashflow_event,
                        session_id=session.id,
                        active_turn=turn_id,
                        snapshot_id=profile["snapshot_id"],
                    ):
                        raise HTTPException(status_code=409, detail="generated UI event is stale")
                    if intent.create_draft:
                        draft_result = create_plan_draft(
                            PlanDraftRequest(
                                scenario_id=scenario["scenario_id"],
                                base_snapshot_id=profile["snapshot_id"],
                                base_version=profile["version"],
                            ),
                            session,
                        )
                        event = UiEvent(
                            schema_version=1,
                            session_id=session.id,
                            turn_id=turn_id,
                            tool_call_id=str(uuid4()),
                            snapshot_id=profile["snapshot_id"],
                            type="ui.draft",
                            payload=draft_result,
                        )
                        if not accept_event(
                            event,
                            session_id=session.id,
                            active_turn=turn_id,
                            snapshot_id=profile["snapshot_id"],
                        ):
                            raise HTTPException(status_code=409, detail="generated UI event is stale")
                        events.extend((asdict(cashflow_event), asdict(event)))
                        fallback = (
                            scenario_assumption_note
                            + "Đã chuẩn bị bản nháp để bạn xem lại và xác nhận trên màn hình. "
                            "Chưa có gì được lưu thành kế hoạch."
                        )
                        # The draft now carries this purchase; start fresh.
                        purchase_frames.clear(context_key)
                        frame_handled = True
                    else:
                        events.append(asdict(cashflow_event))
                        remember(intent, used_sources)
                        fallback = scenario_assumption_note + (
                            f"Theo mô phỏng từ hồ sơ hiện tại, tổng chi phí là "
                            f"{render(facts['f3'], 'text', as_of)}; số dư thấp nhất là "
                            f"{render(facts['f4'], 'text', as_of)} và phần thiếu so với "
                            f"quỹ dự trữ là {render(facts['f5'], 'text', as_of)}."
                        )
                    if echo_purchase_inputs:
                        fallback = _understood_purchase_text(scenario_purchase) + fallback
                    assistant_text = _compose_template_reply(
                        fallback, facts, user_text=body.input_text, as_of=as_of
                    )
        elif _planning_control_intent(body.input_text) == "confirm_attempt":
            # A spoken "save it" never writes; say where saving actually happens.
            assistant_text = (
                "Mình không lưu gì bằng lời nói. Khi có bản nháp, bạn xem lại và bấm xác nhận trên "
                "màn hình thì kế hoạch mới được lưu. Muốn tạo bản nháp, bạn nói “tạo bản nháp” nhé."
            )
        elif intent.kind == "unknown" and money_period_question(body.input_text) and (
            year_reply := _named_year_reply(body.input_text, session)
        ):
            assistant_text = year_reply
        else:
            # No typed route: let the model chat (greet back, empathize, steer
            # off-topic or investment questions) behind the output guard. It
            # sees no profile data and its reply may not contain any number.
            chat = (
                intent_interpreter.smalltalk(body.input_text)
                if intent_interpreter is not None and llm_call_limiter.allow("global")
                else None
            )
            chat_reply = chat.reply if chat is not None else None
            semantic_answered = False
            if chat is not None and chat.data_question and semantic_planner_configured():
                # A question about the user's own data: try the catalog-bounded
                # lookup first; the model's honest fallback is used only when the
                # catalog cannot represent it (e.g. no recipient names in the ledger).
                try:
                    answer = _semantic_ask(body.input_text, body.snapshot_id, session, profile)
                except HTTPException as exc:
                    if exc.status_code not in (404, 422, 503):
                        raise
                else:
                    chat_reply = _semantic_answer(answer["result"], answer["query"])
                    semantic_answered = True
            if chat is not None and chat.data_question and not semantic_answered:
                # The catalog could not answer: let the model pick a few read-only tools (at most two
                # rounds), then phrase the answer from the facts they returned. It may also ask one
                # clarifying question. Anything unusable keeps the honest reply above.
                loop = _read_loop_turn(body.input_text, session, profile, turn_id=turn_id, as_of=as_of)
                chat_reply = loop.text or loop.question or chat_reply
            assistant_text = chat_reply or (
                "Mình chưa hiểu ý bạn lắm. Bạn có thể hỏi số tiền an toàn để chi, chi tiêu "
                "hoặc thu nhập của một tháng đã qua, dự báo số dư hay chi tiêu, xem lại hồ sơ, mô phỏng "
                "hoặc so sánh cách trả khi mua một món, hay lập kế hoạch cho mục tiêu."
            )

        if not frame_handled:
            # A side question keeps the frame; it only uses up one of its turns.
            purchase_frames.tick(context_key)
        return {
            "schema_version": 1,
            "session_id": session.id,
            "turn_id": turn_id,
            "snapshot_id": profile["snapshot_id"],
            "assistant_text": assistant_text,
            "events": events,
            "workflow_id": None,
            "workflow_revision": None,
            "workflow": None,
        }

    def _owned_conversation(connection: Connection, session_id: str, conversation_id: str) -> Row:
        row = connection.execute(
            select(conversations).where(
                conversations.c.id == conversation_id, conversations.c.session_id == session_id
            )
        ).first()
        if row is None:
            raise HTTPException(status_code=404, detail="conversation not found")
        return row

    @app.post("/conversations")
    def create_conversation(session: Annotated[Row, Depends(current_session)]):
        conversation_id = str(uuid4())
        with engine.begin() as connection:
            connection.execute(conversations.insert().values(
                id=conversation_id, session_id=session.id, state_json={}
            ))
        return {"id": conversation_id, "messages": []}

    @app.get("/conversations")
    def list_conversations(session: Annotated[Row, Depends(current_session)]):
        with db() as connection:
            rows = connection.execute(
                select(conversations.c.id, conversations.c.created_at, conversations.c.state_json)
                .where(conversations.c.session_id == session.id)
                .order_by(conversations.c.created_at.desc())
                .limit(30)
            ).all()
        return {"conversations": [
            {"id": row.id, "created_at": row.created_at,
             "title": row.state_json.get("title", "Cuộc trò chuyện mới")}
            for row in rows
        ]}

    @app.get("/conversations/{conversation_id}")
    def get_conversation(conversation_id: str, session: Annotated[Row, Depends(current_session)]):
        with db() as connection:
            _owned_conversation(connection, session.id, conversation_id)
            rows = connection.execute(
                select(conversation_messages.c.id, conversation_messages.c.role, conversation_messages.c.text)
                .where(conversation_messages.c.session_id == session.id,
                       conversation_messages.c.conversation_id == conversation_id)
                .order_by(conversation_messages.c.sequence)
                .limit(200)
            ).all()
        return {"id": conversation_id, "messages": [dict(row._mapping) for row in rows]}

    @app.delete("/conversations/{conversation_id}", status_code=204)
    def delete_conversation(conversation_id: str, session: Annotated[Row, Depends(current_session)]):
        with engine.begin() as connection:
            _owned_conversation(connection, session.id, conversation_id)
            connection.execute(conversation_messages.delete().where(
                conversation_messages.c.session_id == session.id,
                conversation_messages.c.conversation_id == conversation_id,
            ))
            connection.execute(conversations.delete().where(
                conversations.c.session_id == session.id,
                conversations.c.id == conversation_id,
            ))
        memory_key = _agent_memory_key(session.id, conversation_id)
        purchase_frames.clear(memory_key)
        shown_options.clear(memory_key)
        return Response(status_code=204)

    @app.post("/conversations/{conversation_id}/image")
    async def upload_conversation_image(
        conversation_id: str, snapshot_id: str, request: Request,
        session: Annotated[Row, Depends(current_session)],
    ):
        with db() as connection:
            _owned_conversation(connection, session.id, conversation_id)
            profile = _load_profile(connection, session.id)
        if snapshot_id != profile["snapshot_id"]:
            raise HTTPException(409, "snapshot_id is stale")
        if not os.environ.get("FINTWIN_DEEPSEEK_API_KEY", "").strip():
            raise HTTPException(503, "DeepSeek chưa được cấu hình.")
        if not bill_vision_limiter.allow(str(session.id)) or not llm_call_limiter.allow("global"):
            raise HTTPException(429, "Vui lòng thử lại sau.")
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > bill_vision.MAX_IMAGE_BYTES:
                raise HTTPException(413, "Ảnh tối đa 5 MB.")
        try:
            image, mime = await run_in_threadpool(bill_vision.normalize_image, bytes(data))
            document = await run_in_threadpool(bill_vision.read_document, image, mime)
        except bill_vision.InvalidImage as exc:
            raise HTTPException(422, str(exc)) from exc
        except bill_vision.VisionUnavailable as exc:
            raise HTTPException(502, str(exc)) from exc
        attachment_id = str(uuid.uuid4())
        with engine.begin() as connection:
            current = connection.execute(select(conversations).where(
                conversations.c.id == conversation_id, conversations.c.session_id == session.id,
            ).with_for_update()).first()
            if current is None:
                raise HTTPException(404, "conversation not found")
            _assert_planning_pin(connection, session_id=session.id,
                                 snapshot_id=snapshot_id, base_version=profile["version"])
            state = dict(current.state_json)
            state["pending_image"] = {"id": attachment_id, "document": document}
            connection.execute(conversations.update().where(
                conversations.c.id == conversation_id, conversations.c.session_id == session.id,
            ).values(state_json=state))
        return {"attachment_id": attachment_id, "text": document["text"]}

    def _conversation_turn_once(
        conversation_id: str, body: ConversationTurnRequest, session: Row,
    ) -> dict[str, Any]:
        with db() as connection:
            conversation = _owned_conversation(connection, session.id, conversation_id)
            profile = _load_profile(connection, session.id)
            count = connection.execute(
                select(func.count()).select_from(conversation_messages).where(
                    conversation_messages.c.conversation_id == conversation_id,
                    conversation_messages.c.session_id == session.id,
                )
            ).scalar_one()
        if count >= 198:
            raise HTTPException(status_code=429, detail="conversation is full; start a new one")
        if body.snapshot_id != profile["snapshot_id"]:
            raise HTTPException(status_code=409, detail="snapshot_id is stale")

        as_of = date.fromisoformat(profile["as_of"])
        memory_key = _agent_memory_key(session.id, conversation_id)
        image_context = conversation.state_json.get("active_image")
        if body.attachment_id is not None:
            pending = conversation.state_json.get("pending_image")
            candidates = [item for item in (pending, image_context) if item and item["id"] == body.attachment_id]
            if not candidates:
                raise HTTPException(409, "attachment_id is stale or not owned by this conversation")
            image_context = candidates[0]
        insight_intent = parse_insight_intent(body.input_text, as_of=as_of)
        candidate_intent = insight_intent or parse_text_intent(body.input_text, as_of=as_of)
        active_frame = purchase_frames.get(
            memory_key, snapshot_id=profile["snapshot_id"], base_version=profile["version"]
        )
        frame_followup = bool(
            active_frame is not None
            and not mentions_date(body.input_text)
            and merge_followup_with_sources(
                active_frame,
                without_unsupported_rule_amount(candidate_intent, body.input_text),
                body.input_text,
                as_of,
            ) is not None
        )
        social_turn = (
            body.workflow_id is None
            and not frame_followup
            and is_social_turn(body.input_text)
            and not any(value is not None for value, _ in _amounts(body.input_text))
            and candidate_intent.kind in {"unknown", "greeting"}
            and insight_intent is None
        )
        if image_context is not None:
            if not agent_turn_limiter.allow(session.id):
                raise HTTPException(429, "too many agent turns; slow down")
            result = _agent_core_turn(
                body, session, profile, _next_turn_id(session.id), memory_key,
                image_document=image_context["document"],
            )
            if result is None:
                result = {
                    "schema_version": 1, "session_id": session.id, "turn_id": _next_turn_id(session.id),
                    "snapshot_id": profile["snapshot_id"],
                    "assistant_text": image_fallback(image_context["document"]), "events": [],
                    "workflow_id": None, "workflow_revision": None, "workflow": None,
                }
            _assert_agent_result_current(session.id, profile, body, result)
        elif social_turn:
            with db() as connection:
                recent = connection.execute(
                    select(conversation_messages.c.role, conversation_messages.c.text)
                    .where(
                        conversation_messages.c.session_id == session.id,
                        conversation_messages.c.conversation_id == conversation_id,
                    )
                    .order_by(conversation_messages.c.sequence.desc())
                    .limit(6)
                ).all()
            if not agent_turn_limiter.allow(session.id):
                raise HTTPException(status_code=429, detail="too many agent turns; slow down")
            history = [dict(row._mapping) for row in reversed(recent)]
            model_reply = None
            core_result = (
                _agent_core_turn(body, session, profile, _next_turn_id(session.id), memory_key)
                if _core_enabled() else None
            )
            if core_result is None and conversation_client is not None and llm_call_limiter.allow("global"):
                model_reply = social_reply(conversation_client, body.input_text, history)
            if core_result is not None:
                result = core_result
                _assert_agent_result_current(session.id, profile, body, result)
            elif model_reply is not None and model_reply.needs_finance_tools:
                result = _execute_agent_turn(
                    body.model_copy(update={"request_id": None}), session, profile,
                    memory_key=memory_key, remember_speech=False, rate_limit_checked=True,
                )
            else:
                result = {
                    "schema_version": 1,
                    "session_id": session.id,
                    "turn_id": _next_turn_id(session.id),
                    "snapshot_id": profile["snapshot_id"],
                    "assistant_text": (
                        model_reply.reply if model_reply is not None and model_reply.reply
                        else social_fallback(body.input_text)
                    ),
                    "events": [],
                    "workflow_id": None,
                    "workflow_revision": None,
                    "workflow": None,
                }
                _assert_agent_result_current(session.id, profile, body, result)
        else:
            # The persisted chat is an adapter to the same typed finance gateway as
            # `/agent/turns`; only its short-lived purchase memory is conversation-scoped.
            gateway_body = body.model_copy(update={"request_id": None})
            result = _execute_agent_turn(
                gateway_body, session, profile, memory_key=memory_key, remember_speech=False
            )

        with engine.begin() as connection:
            current = connection.execute(
                select(conversations).where(
                    conversations.c.id == conversation_id,
                    conversations.c.session_id == session.id,
                ).with_for_update()
            ).first()
            if current is None:
                raise HTTPException(status_code=404, detail="conversation not found")
            sequence = connection.execute(
                select(func.count()).select_from(conversation_messages).where(
                    conversation_messages.c.conversation_id == conversation_id,
                    conversation_messages.c.session_id == session.id,
                )
            ).scalar_one()
            if sequence >= 198:
                raise HTTPException(status_code=429, detail="conversation is full; start a new one")
            current_state = dict(current.state_json)
            if image_context is not None:
                current_state["active_image"] = image_context
                if current_state.get("pending_image", {}).get("id") == image_context["id"]:
                    current_state.pop("pending_image", None)
            if sequence == 0:
                current_state["title"] = body.input_text[:48]
            connection.execute(
                conversations.update().where(
                    conversations.c.id == current.id,
                    conversations.c.session_id == session.id,
                ).values(state_json=current_state)
            )
            connection.execute(conversation_messages.insert(), [
                {
                    "id": str(uuid4()), "session_id": session.id,
                    "conversation_id": conversation_id, "role": role, "text": value,
                    "sequence": sequence + offset,
                }
                for role, value, offset in (
                    ("user", body.input_text, 0),
                    ("assistant", result["assistant_text"], 1),
                )
            ])
        if voice_worker is not None:
            speech_turns.remember(result, profile["version"])
        return result

    @app.post("/conversations/{conversation_id}/turns")
    def conversation_turn(
        conversation_id: str, body: ConversationTurnRequest,
        session: Annotated[Row, Depends(current_session)],
    ):
        with db() as connection:
            _owned_conversation(connection, session.id, conversation_id)
            profile = _load_profile(connection, session.id)
        request_id = body.request_id
        if request_id is not None:
            replay = conversation_turn_replay.begin(
                session.id, request_id, f"{conversation_id}:{body.model_dump_json()}", profile["version"]
            )
            if replay is not None:
                return replay
        receipt = None
        lock_key = f"{session.id}:{conversation_id}"
        turn_lock = None
        try:
            turn_lock = conversation_turn_locks.acquire(lock_key)
            if turn_lock is None:
                raise HTTPException(
                    status_code=409,
                    detail="agent turn is still processing; retry with the same request_id",
                )
            receipt = _conversation_turn_once(conversation_id, body, session)
            return receipt
        finally:
            if turn_lock is not None:
                conversation_turn_locks.release(lock_key, turn_lock)
            if request_id is not None:
                conversation_turn_replay.finish(session.id, request_id, receipt)

    return app


app = create_app()
