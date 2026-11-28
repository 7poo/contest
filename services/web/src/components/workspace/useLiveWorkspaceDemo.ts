import { useCallback, useState } from "react";
import { api, ApiError } from "../../api";
import type { Profile, Session } from "../../api";
import { addDays } from "../../state/dates";
import type { UiComponentEvent } from "./registry";
import type { CashflowEventPayload } from "./payloads";

export interface LiveWorkspaceDemoState {
  events: UiComponentEvent[];
  busy: boolean;
  error: string;
  runFinancialSummaryDemo: () => Promise<void>;
  runCashPurchaseDemo: () => Promise<void>;
  clear: () => void;
}

/**
 * F04's human-usable verification trigger. There is no voice/chat-driven
 * trigger for `/tools/financial-summary` or `/tools/simulate-purchase` yet
 * (that is F05, blocked on the AI realtime track) — this hook is an
 * explicit, temporary stand-in: each `run*Demo()` calls one real backend
 * tool, then wraps its *actual response* in the same `{type, payload}`
 * shape a future event-stream message would carry and feeds it through the
 * exact same closed registry (`registry.tsx`) a real event would go
 * through. Nothing here invents a number — every field copied into the
 * payload below is read straight off the server response.
 */
export function useLiveWorkspaceDemo(
  session: Session | null,
  profile: Profile | null,
  token: string | null,
): LiveWorkspaceDemoState {
  const [events, setEvents] = useState<UiComponentEvent[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const pushCashflowEvent = useCallback((payload: CashflowEventPayload) => {
    setEvents((prev) => [{ type: "ui.cashflow", payload, key: crypto.randomUUID() }, ...prev]);
  }, []);

  const runFinancialSummaryDemo = useCallback(async () => {
    if (!token || !profile || !session || busy) return;
    setBusy(true);
    setError("");
    try {
      // Short horizon so this matches the frozen contest fixture the
      // backend ships today (as_of + 2 days -> available_vnd=12,000,000,
      // shortfall_vnd=0 per tests/test_finance.py), without hard-coding a
      // calendar date that would drift if the fixture's as_of ever moves.
      const horizon = addDays(profile.as_of, 2);
      const result = await api.financialSummary(token, horizon);
      if (result.snapshot_id !== profile.snapshot_id) {
        setError("Hồ sơ đã thay đổi. Hãy tải lại trang trước khi thử lại.");
        return;
      }
      pushCashflowEvent({
        source: "financial_summary",
        snapshot_id: result.snapshot_id,
        reserve_vnd: result.reserve_vnd,
        series: result.series,
        summary: {
          as_of: result.as_of,
          balance_vnd: result.balance_vnd,
          available_vnd: result.available_vnd,
          shortfall_vnd: result.shortfall_vnd,
          minimum_balance_vnd: result.minimum_balance_vnd,
        },
      });
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Không gọi được /tools/financial-summary lúc này.");
    } finally {
      setBusy(false);
    }
  }, [token, profile, session, busy, pushCashflowEvent]);

  const runCashPurchaseDemo = useCallback(async () => {
    if (!token || !profile || !session || busy) return;
    setBusy(true);
    setError("");
    try {
      const horizon = addDays(profile.as_of, 2);
      const scenario = await api.simulatePurchase(token, {
        amount_vnd: 25_000_000,
        payment_type: "cash",
        purchase_date: profile.as_of,
        horizon_date: horizon,
      });
      if (scenario.snapshot_id !== profile.snapshot_id) {
        setError("Hồ sơ đã thay đổi. Hãy tải lại trang trước khi thử lại.");
        return;
      }
      pushCashflowEvent({
        source: "simulate_purchase",
        snapshot_id: scenario.snapshot_id,
        // The scenario result doesn't repeat reserve_vnd (it's a property
        // of the profile, not of the purchase) — reading it from the same
        // already-fetched profile, not recomputing it.
        reserve_vnd: profile.reserve_vnd,
        series: scenario.result.series,
        scenario: {
          payment_type: scenario.result.payment_type,
          amount_vnd: scenario.result.amount_vnd,
          total_cost_vnd: scenario.result.total_cost_vnd,
          fees_vnd: scenario.result.fees_vnd,
          minimum_balance_vnd: scenario.result.minimum_balance_vnd,
          reserve_shortfall_vnd: scenario.result.reserve_shortfall_vnd,
        },
      });
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Không gọi được /tools/simulate-purchase lúc này.");
    } finally {
      setBusy(false);
    }
  }, [token, profile, session, busy, pushCashflowEvent]);

  const clear = useCallback(() => setEvents([]), []);

  return { events, busy, error, runFinancialSummaryDemo, runCashPurchaseDemo, clear };
}
