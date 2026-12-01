/**
 * Runtime guards for the `payload` carried inside a workspace UI component
 * event. `payload` always arrives as `unknown`: whether it comes from a
 * future `/agent/turns` event stream (F05, not built yet) or — for this
 * slice — from wrapping a real tool response ourselves in
 * `useLiveWorkspaceDemo.ts` — AGENTS.md treats model/transcript-adjacent
 * output as untrusted input that must be validated at a boundary before
 * anything renders it. These guards are that boundary for the workspace
 * registry (`registry.tsx`): a payload that doesn't match is rejected, never
 * rendered with a best-effort guess.
 */
import type { AgentWorkflowForecast, CashPoint } from "../../api";

export interface CashflowEventSummary {
  as_of: string;
  balance_vnd: number;
  available_vnd: number;
  shortfall_vnd: number;
  minimum_balance_vnd: number;
}

export interface CashflowEventScenario {
  payment_type: string;
  amount_vnd: number;
  total_cost_vnd: number;
  fees_vnd: number;
  minimum_balance_vnd: number;
  reserve_shortfall_vnd: number;
}

/**
 * Payload shape for a `ui.cashflow` event. Built from either
 * `POST /tools/financial-summary` (`summary` present) or
 * `POST /tools/simulate-purchase` (`scenario` present) — the task's own
 * wording treats both as "cashflow series" data for the same chart. Every
 * field here is copied verbatim from a server response; nothing is computed.
 */
interface CashflowEventBase {
  snapshot_id: string;
  reserve_vnd: number;
  series: CashPoint[];
}

export interface FinancialSummaryEventPayload extends CashflowEventBase {
  source: "financial_summary";
  /** Requested tool horizon; series can end before this date. */
  horizon_date: string;
  summary: CashflowEventSummary;
  scenario?: never;
}

export interface SimulatePurchaseEventPayload extends CashflowEventBase {
  source: "simulate_purchase";
  horizon_date?: never;
  summary?: never;
  scenario: CashflowEventScenario;
}

export type CashflowEventPayload = FinancialSummaryEventPayload | SimulatePurchaseEventPayload;

function isFiniteNumber(value: unknown): value is number {
  // Every numeric field in these UI payloads is an integer VND amount.
  return typeof value === "number" && Number.isSafeInteger(value);
}

function isIsoDateString(value: unknown): value is string {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
}

function isCashPoint(value: unknown): value is CashPoint {
  if (typeof value !== "object" || value === null) return false;
  const point = value as Record<string, unknown>;
  return isIsoDateString(point.date) && isFiniteNumber(point.balance_vnd) && isFiniteNumber(point.reserve_gap_vnd);
}

function isCashflowEventSummary(value: unknown): value is CashflowEventSummary {
  if (typeof value !== "object" || value === null) return false;
  const summary = value as Record<string, unknown>;
  return (
    isIsoDateString(summary.as_of) &&
    isFiniteNumber(summary.balance_vnd) &&
    isFiniteNumber(summary.available_vnd) &&
    isFiniteNumber(summary.shortfall_vnd) &&
    isFiniteNumber(summary.minimum_balance_vnd)
  );
}

function isCashflowEventScenario(value: unknown): value is CashflowEventScenario {
  if (typeof value !== "object" || value === null) return false;
  const scenario = value as Record<string, unknown>;
  return (
    typeof scenario.payment_type === "string" &&
    isFiniteNumber(scenario.amount_vnd) &&
    isFiniteNumber(scenario.total_cost_vnd) &&
    isFiniteNumber(scenario.fees_vnd) &&
    isFiniteNumber(scenario.minimum_balance_vnd) &&
    isFiniteNumber(scenario.reserve_shortfall_vnd)
  );
}

export function isCashflowEventPayload(value: unknown): value is CashflowEventPayload {
  if (typeof value !== "object" || value === null) return false;
  const payload = value as Record<string, unknown>;
  if (typeof payload.snapshot_id !== "string" || payload.snapshot_id === "") return false;
  if (!isFiniteNumber(payload.reserve_vnd)) return false;
  if (!Array.isArray(payload.series) || !payload.series.every(isCashPoint)) return false;
  if (payload.source === "financial_summary") {
    return isIsoDateString(payload.horizon_date) && isCashflowEventSummary(payload.summary) && payload.scenario === undefined;
  }
  if (payload.source === "simulate_purchase") {
    return isCashflowEventScenario(payload.scenario) && payload.summary === undefined && payload.horizon_date === undefined;
  }
  return false;
}

export interface ToolFailedPayload {
  message: string;
}

export function isToolFailedPayload(value: unknown): value is ToolFailedPayload {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as Record<string, unknown>).message === "string" &&
    (value as Record<string, unknown>).message !== ""
  );
}

// ---------------------------------------------------------------------------
// ui.comparison (F04.4) — built from a real POST /tools/compare-options
// response. Each compared scenario's `result` is either a purchase
// scenario's SimulatePurchaseResult (has `payment_type`) or a goal-optimizer
// scenario's result (has `feasible`); the wire response doesn't label which,
// so this narrows by shape instead of trusting a client-side tag.
// ---------------------------------------------------------------------------

export interface PurchaseOptionResult {
  payment_type: string;
  amount_vnd: number;
  total_cost_vnd: number;
  fees_vnd: number;
  minimum_balance_vnd: number;
  reserve_shortfall_vnd: number;
}

export interface OptimizationUnmetGoal {
  goal_id: string;
  name: string;
  shortfall_remaining_vnd: number;
  reason: string;
}

export interface OptimizationOptionResult {
  feasible: boolean;
  reason: string | null;
  reserve_vnd: number;
  minimum_balance_vnd: number;
  allocation: Record<string, number>;
  unmet_goals: OptimizationUnmetGoal[];
}

interface PlanningBalance {
  minimum_balance_vnd: number;
  minimum_balance_date: string;
  reserve_shortfall_vnd: number;
}

interface PlanningGoalOutcome {
  goal_id: string;
  name: string;
  deadline: string;
  target_vnd: number;
  already_funded_vnd: number;
  new_allocation_vnd: number;
  funded_at_deadline_vnd: number;
  remaining_gap_vnd: number;
}

interface PlanningAllocationDelta {
  goal_id: string;
  name: string;
  baseline_option_vnd: number;
  changed_priority_option_vnd: number;
  delta_vnd: number;
}

interface PlanningBalanceComparison {
  before_allocation: PlanningBalance;
  after_allocation: PlanningBalance;
}

interface PlanningOptionOutput {
  allocation_timing: "goal_deadline_lump_sum";
  goals: PlanningGoalOutcome[];
  planned: PlanningBalanceComparison;
  stress: PlanningBalanceComparison & { forecast_month_start: string };
  draft_eligible: boolean;
}

export interface CompareOptionsEventOption {
  scenario_id: string;
  assumptions: Record<string, unknown>;
  result: PurchaseOptionResult | OptimizationOptionResult;
  created_at: string;
  planning_output?: PlanningOptionOutput;
}

export interface CompareOptionsEventPayload {
  snapshot_id: string;
  horizon_date: string;
  assumptions_note: string;
  options: CompareOptionsEventOption[];
  /** Present for a server-owned multi-turn planning comparison. */
  workflow_id?: string;
  workflow_revision?: number;
  allocation_deltas?: PlanningAllocationDelta[];
}

/** Runtime boundary for the typed forecast artifact carried by planning options. */
export function isAgentWorkflowForecast(value: unknown): value is AgentWorkflowForecast {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const forecast = value as Record<string, unknown>;
  const isIsoDate = (candidate: unknown): candidate is string =>
    typeof candidate === "string" && /^\d{4}-\d{2}-\d{2}$/.test(candidate);
  const isMonth = (candidate: unknown): candidate is string =>
    typeof candidate === "string" && /^\d{4}-(0[1-9]|1[0-2])$/.test(candidate);
  const validSourceTable =
    forecast.source_table === undefined ||
    forecast.source_table === "ledger_transactions" ||
    forecast.source_table === "ledger_transactions+ledger_reconciliation_entries";
  const validHistoryScope =
    forecast.history_scope === undefined ||
    forecast.history_scope === "seed_only" ||
    forecast.history_scope === "seed_plus_confirmed_reconciliation";
  return (
    forecast.source === "ledger_transactions" &&
    validSourceTable &&
    validHistoryScope &&
    forecast.basis === "synthetic" &&
    isIsoDate(forecast.cutoff) &&
    typeof forecast.seed_version === "string" &&
    forecast.seed_version.length > 0 &&
    typeof forecast.model_version === "string" &&
    forecast.model_version.length > 0 &&
    forecast.method === "median_last_3_complete_months" &&
    Array.isArray(forecast.training_months) &&
    forecast.training_months.length === 3 &&
    forecast.training_months.every(isMonth)
  );
}

export function isPurchaseOptionResult(value: unknown): value is PurchaseOptionResult {
  if (typeof value !== "object" || value === null) return false;
  const result = value as Record<string, unknown>;
  return (
    typeof result.payment_type === "string" &&
    isFiniteNumber(result.amount_vnd) &&
    isFiniteNumber(result.total_cost_vnd) &&
    isFiniteNumber(result.fees_vnd) &&
    isFiniteNumber(result.minimum_balance_vnd) &&
    isFiniteNumber(result.reserve_shortfall_vnd)
  );
}

function isOptimizationUnmetGoal(value: unknown): value is OptimizationUnmetGoal {
  if (typeof value !== "object" || value === null) return false;
  const goal = value as Record<string, unknown>;
  return (
    typeof goal.goal_id === "string" &&
    typeof goal.name === "string" &&
    isFiniteNumber(goal.shortfall_remaining_vnd) &&
    typeof goal.reason === "string"
  );
}

export function isOptimizationOptionResult(value: unknown): value is OptimizationOptionResult {
  if (typeof value !== "object" || value === null) return false;
  const result = value as Record<string, unknown>;
  if (typeof result.feasible !== "boolean") return false;
  if (result.reason !== null && typeof result.reason !== "string") return false;
  if (!isFiniteNumber(result.reserve_vnd) || !isFiniteNumber(result.minimum_balance_vnd)) return false;
  if (typeof result.allocation !== "object" || result.allocation === null) return false;
  if (!Object.values(result.allocation as Record<string, unknown>).every(isFiniteNumber)) return false;
  return Array.isArray(result.unmet_goals) && result.unmet_goals.every(isOptimizationUnmetGoal);
}

function isPlanningRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonnegativeVnd(value: unknown): value is number {
  return isFiniteNumber(value) && value >= 0;
}

function isPlanningBalance(value: unknown): value is PlanningBalance {
  return isPlanningRecord(value) && isFiniteNumber(value.minimum_balance_vnd) &&
    isIsoDateString(value.minimum_balance_date) && isNonnegativeVnd(value.reserve_shortfall_vnd);
}

function isPlanningBalanceComparison(value: unknown): value is PlanningBalanceComparison {
  return isPlanningRecord(value) && isPlanningBalance(value.before_allocation) &&
    isPlanningBalance(value.after_allocation);
}

function isPlanningGoalOutcome(value: unknown): value is PlanningGoalOutcome {
  return isPlanningRecord(value) && typeof value.goal_id === "string" && typeof value.name === "string" &&
    isIsoDateString(value.deadline) && isNonnegativeVnd(value.target_vnd) &&
    isNonnegativeVnd(value.already_funded_vnd) && isNonnegativeVnd(value.new_allocation_vnd) &&
    isNonnegativeVnd(value.funded_at_deadline_vnd) && isNonnegativeVnd(value.remaining_gap_vnd);
}

function isPlanningOptionOutput(value: unknown): value is PlanningOptionOutput {
  return isPlanningRecord(value) && value.allocation_timing === "goal_deadline_lump_sum" &&
    typeof value.draft_eligible === "boolean" && Array.isArray(value.goals) &&
    value.goals.every(isPlanningGoalOutcome) && isPlanningBalanceComparison(value.planned) &&
    isPlanningRecord(value.stress) && isIsoDateString(value.stress.forecast_month_start) &&
    isPlanningBalanceComparison(value.stress);
}

function isPlanningAllocationDelta(value: unknown): value is PlanningAllocationDelta {
  return isPlanningRecord(value) && typeof value.goal_id === "string" && typeof value.name === "string" &&
    isNonnegativeVnd(value.baseline_option_vnd) && isNonnegativeVnd(value.changed_priority_option_vnd) &&
    isFiniteNumber(value.delta_vnd);
}

function isCompareOptionsEventOption(value: unknown): value is CompareOptionsEventOption {
  if (typeof value !== "object" || value === null) return false;
  const option = value as Record<string, unknown>;
  if (typeof option.scenario_id !== "string" || option.scenario_id === "") return false;
  if (typeof option.assumptions !== "object" || option.assumptions === null || Array.isArray(option.assumptions)) return false;
  const assumptions = option.assumptions as Record<string, unknown>;
  if (assumptions.forecast !== undefined && !isAgentWorkflowForecast(assumptions.forecast)) return false;
  if (typeof option.created_at !== "string") return false;
  if (option.planning_output !== undefined &&
    (!isOptimizationOptionResult(option.result) || !isPlanningOptionOutput(option.planning_output))) return false;
  return isPurchaseOptionResult(option.result) || isOptimizationOptionResult(option.result);
}

/**
 * Boundary validator for a `ui.comparison` payload — rejects (rather than
 * renders with a best-effort guess) anything that doesn't match a real
 * `POST /tools/compare-options` response, including the request's own
 * `scenario_ids` bound of 2..5 distinct scenarios.
 */
export function isCompareOptionsEventPayload(value: unknown): value is CompareOptionsEventPayload {
  if (typeof value !== "object" || value === null) return false;
  const payload = value as Record<string, unknown>;
  if (typeof payload.snapshot_id !== "string" || payload.snapshot_id === "") return false;
  if (!isIsoDateString(payload.horizon_date)) return false;
  if (typeof payload.assumptions_note !== "string") return false;
  const hasWorkflowId = payload.workflow_id !== undefined;
  const hasWorkflowRevision = payload.workflow_revision !== undefined;
  if (
    hasWorkflowId !== hasWorkflowRevision ||
    (hasWorkflowId && (typeof payload.workflow_id !== "string" || payload.workflow_id === "")) ||
    (hasWorkflowRevision &&
      (typeof payload.workflow_revision !== "number" ||
        !Number.isSafeInteger(payload.workflow_revision) ||
        payload.workflow_revision < 0))
  ) {
    return false;
  }
  if (!Array.isArray(payload.options) || payload.options.length < 2 || payload.options.length > 5) return false;
  if (!payload.options.every(isCompareOptionsEventOption)) return false;
  const hasPlanningOutput = payload.options.some((option) => option.planning_output !== undefined);
  if (hasPlanningOutput || payload.allocation_deltas !== undefined) {
    return hasWorkflowId && payload.options.length === 2 &&
      payload.options.every((option) => option.planning_output !== undefined) &&
      Array.isArray(payload.allocation_deltas) && payload.allocation_deltas.every(isPlanningAllocationDelta);
  }
  return true;
}
