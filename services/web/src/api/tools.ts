import { request } from "./client";
import type {
  CompareOptionsRequest,
  CompareOptionsResult,
  FinancialSummary,
  OptimizeGoalsRequest,
  OptimizeGoalsResult,
  SafeSpend,
  ScenarioResult,
  SimulatePurchaseRequest,
} from "./types";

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
 * POST /tools/compare-options — implemented (B05.4), but the comparison
 * table UI (F04.4) is out of scope for this slice — it depends on B06's goal
 * optimizer, which is being built in parallel. `CompareOptionsResult` below
 * may not list every field the live route returns (e.g. `assumptions_note`);
 * left unverified here since nothing in this slice calls this function.
 */
export function compareOptions(
  token: string,
  body: CompareOptionsRequest,
  signal?: AbortSignal,
): Promise<CompareOptionsResult> {
  return request<CompareOptionsResult>("/tools/compare-options", { method: "POST", token, body, signal });
}

/** POST /tools/optimize-goals — v0.2 proposed, NOT implemented. */
export function optimizeGoals(
  token: string,
  body: OptimizeGoalsRequest,
  signal?: AbortSignal,
): Promise<OptimizeGoalsResult> {
  return request<OptimizeGoalsResult>("/tools/optimize-goals", { method: "POST", token, body, signal });
}
