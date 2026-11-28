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
import type { CashPoint } from "../../api";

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
export interface CashflowEventPayload {
  source: "financial_summary" | "simulate_purchase";
  snapshot_id: string;
  reserve_vnd: number;
  series: CashPoint[];
  summary?: CashflowEventSummary;
  scenario?: CashflowEventScenario;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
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
  if (payload.source !== "financial_summary" && payload.source !== "simulate_purchase") return false;
  if (typeof payload.snapshot_id !== "string" || payload.snapshot_id === "") return false;
  if (!isFiniteNumber(payload.reserve_vnd)) return false;
  if (!Array.isArray(payload.series) || !payload.series.every(isCashPoint)) return false;
  if (payload.summary !== undefined && !isCashflowEventSummary(payload.summary)) return false;
  if (payload.scenario !== undefined && !isCashflowEventScenario(payload.scenario)) return false;
  return true;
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
