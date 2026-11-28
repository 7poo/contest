import { request } from "./client";
import type {
  CompareOptionsRequest,
  CompareOptionsResult,
  FinancialSummary,
  OptimizeGoalsRequest,
  OptimizeGoalsResult,
  SafeSpend,
  SimulatePurchaseRequest,
  SimulatePurchaseResult,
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
 * POST /tools/simulate-purchase — v0.1, implemented. Read-only; never writes.
 * Installment requires term_months, total_fees_vnd and first_due_date; the
 * backend returns 422 rather than guessing a fee or due date.
 */
export function simulatePurchase(
  token: string,
  purchase: SimulatePurchaseRequest,
  signal?: AbortSignal,
): Promise<SimulatePurchaseResult> {
  return request<SimulatePurchaseResult>("/tools/simulate-purchase", {
    method: "POST",
    token,
    body: purchase,
    signal,
  });
}

/**
 * POST /tools/financial-summary — v0.2 proposed, NOT implemented. Uses the
 * same safe_to_spend engine; out of scope for this slice (F04).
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

/** POST /tools/compare-options — v0.2 proposed, NOT implemented. */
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
