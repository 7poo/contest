import { request } from "./client";
import type {
  CompareOptionsRequest,
  CompareOptionsResult,
  FinancialSummary,
  OptimizeGoalsRequest,
  OptimizeGoalsResult,
  QueryMetricRequest,
  QueryMetricResult,
  SafeSpend,
  ScenarioResult,
  SimulatePurchaseRequest,
} from "./types";

/** POST /tools/query-metric — typed, read-only semantic metric query. */
export function queryMetric(
  token: string,
  body: QueryMetricRequest,
  signal?: AbortSignal,
): Promise<QueryMetricResult> {
  return request<QueryMetricResult>("/tools/query-metric", { method: "POST", token, body, signal });
}

/** POST /tools/safe-to-spend — v0.1, implemented. Read-only; never writes. */
export function safeToSpend(
  token: string,
  horizonDate: string,
  signal?: AbortSignal,
): Promise<SafeSpend> {
  return request<SafeSpend>("/tools/safe-to-spend", {
    method: "POST",
    token,
    body: { horizon_date: horizonDate },
    signal,
  });
}

/**
 * POST /tools/simulate-purchase — implemented. Read-only; never writes.
 * Installment requires term_months, total_fees_vnd and first_due_date; the
 * backend returns 422 rather than guessing a fee or due date.
 *
 * As of B05.3 (see docs/codemap.md) this returns the locked v0.2
 * `ScenarioResult` envelope (`scenario_id`, `snapshot_id`, `assumptions`,
 * `result`, `created_at`) — `result` keeps the old flat
 * `SimulatePurchaseResult` field names unchanged. This was previously typed
 * as the bare flat result (pre-B05.3 shape); fixed here so callers see what
 * the live backend actually returns today.
 */
export function simulatePurchase(
  token: string,
  purchase: SimulatePurchaseRequest,
  signal?: AbortSignal,
): Promise<ScenarioResult> {
  return request<ScenarioResult>("/tools/simulate-purchase", {
    method: "POST",
    token,
    body: purchase,
    signal,
  });
}

/**
 * POST /tools/financial-summary — implemented (B05.2). Uses the same
 * `safe_to_spend` engine as `/tools/safe-to-spend` plus `as_of`/`balance_vnd`
 * from the profile snapshot. Read-only; never writes.
 */
export function financialSummary(
  token: string,
  horizonDate: string,
  signal?: AbortSignal,
): Promise<FinancialSummary> {
  return request<FinancialSummary>("/tools/financial-summary", {
    method: "POST",
    token,
    body: { horizon_date: horizonDate },
    signal,
  });
}

/**
 * POST /tools/compare-options — implemented (B05.4). F04.4 wires this into
 * the `ui.comparison` registry renderer (see
 * src/components/workspace/ComparisonTable.tsx). Rejects a scenario outside
 * this session (404), or scenarios that don't share a snapshot/horizon_date
 * (409), without revealing which scenario failed which check. Read-only;
 * never writes.
 */
export function compareOptions(
  token: string,
  body: CompareOptionsRequest,
  signal?: AbortSignal,
): Promise<CompareOptionsResult> {
  return request<CompareOptionsResult>("/tools/compare-options", { method: "POST", token, body, signal });
}

/**
 * POST /tools/optimize-goals — implemented (B06), despite the "v0.2
 * proposed, NOT implemented" note this comment previously carried (verified
 * directly against services/api/fintwin/app.py for F04.4). Takes only
 * `horizon_date` (see `OptimizeGoalsRequest`'s doc comment in ./types.ts).
 * Persists its result as a `kind='optimization'` scenario, same as
 * simulate-purchase, so it can be referenced by `compareOptions` above.
 * Read-only from the caller's point of view; never writes to a plan.
 */
export function optimizeGoals(
  token: string,
  body: OptimizeGoalsRequest,
  signal?: AbortSignal,
): Promise<OptimizeGoalsResult> {
  return request<OptimizeGoalsResult>("/tools/optimize-goals", { method: "POST", token, body, signal });
}
