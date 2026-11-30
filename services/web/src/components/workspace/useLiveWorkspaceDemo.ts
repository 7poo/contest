import { useCallback, useState } from "react";
import { api, ApiError } from "../../api";
import type { Profile, Session } from "../../api";
import { addDays } from "../../state/dates";
import type { UiComponentEvent } from "./registry";
import type { CashflowEventPayload, CompareOptionsEventPayload } from "./payloads";

const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

const PAYMENT_LABELS: Record<string, string> = {
  cash: "Trả thẳng",
  installment: "Trả góp",
  defer: "Trì hoãn",
};

/**
 * A real, already-persisted scenario this session created (via
 * `/tools/simulate-purchase` or `/tools/optimize-goals`) that F06's "lưu
 * phương án này" action can turn into a plan draft. `scenarioId` is always
 * the server-generated id from that call's response — never a value typed
 * or guessed on the client.
 */
export interface SavableScenario {
  scenarioId: string;
  label: string;
  createdAt: string;
}

export interface LiveWorkspaceDemoState {
  events: UiComponentEvent[];
  /** F06: every scenario_id created by a demo run below, newest first,
   * capped so the list doesn't grow unbounded across a long demo session. */
  scenarios: SavableScenario[];
  busy: boolean;
  error: string;
  runFinancialSummaryDemo: () => Promise<void>;
  runCashPurchaseDemo: () => Promise<void>;
  /** F04.4: builds cash + installment + defer + optimizer scenarios on one shared horizon, then compares them. */
  runComparisonDemo: () => Promise<void>;
  /** F04.4: an installment request missing term/fee/first-due-date must 422, surfaced as a question, never guessed. */
  runMissingInstallmentDemo: () => Promise<void>;
  /** F04.4: comparing against a scenario id that doesn't exist for this session must 404. */
  runScenarioNotFoundDemo: () => Promise<void>;
  /** F04.4: comparing two scenarios simulated with different horizon_dates must 409. */
  runScenarioMismatchDemo: () => Promise<void>;
  clear: () => void;
}

// Long enough to cover the installment demo's 12 monthly payments *and* the
// seeded demo goal's one-year deadline (see services/api/fintwin/seed.py:
// as_of 2026-11-28, goal deadline 2027-11-28) -- /tools/optimize-goals 422s
// if horizon_date precedes any goal's deadline, and /tools/compare-options
// 409s if the compared scenarios weren't all simulated with this same
// horizon_date, so every scenario this hook creates for the comparison demo
// below reuses this one value.
const COMPARISON_HORIZON_DAYS = 366;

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
  const [scenarios, setScenarios] = useState<SavableScenario[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const pushCashflowEvent = useCallback((payload: CashflowEventPayload) => {
    setEvents((prev) => [{ type: "ui.cashflow", payload, key: crypto.randomUUID() }, ...prev]);
  }, []);

  const pushComparisonEvent = useCallback((payload: CompareOptionsEventPayload) => {
    setEvents((prev) => [{ type: "ui.comparison", payload, key: crypto.randomUUID() }, ...prev]);
  }, []);

  // F06: record a real scenario_id as save-able the moment a demo run
  // creates one, so "lưu phương án này" always points at a scenario the
  // server has actually stored (and will re-validate against the current
  // snapshot at /plans/drafts time) — never a client-invented id. Capped at
  // 10 most recent so a long demo session doesn't grow this unbounded.
  const pushScenario = useCallback((scenario: SavableScenario) => {
    setScenarios((prev) => [scenario, ...prev].slice(0, 10));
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
        horizon_date: horizon,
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
      pushScenario({
        scenarioId: scenario.scenario_id,
        label: `Mua ${vnd(scenario.result.amount_vnd)} (${PAYMENT_LABELS[scenario.result.payment_type] ?? scenario.result.payment_type})`,
        createdAt: scenario.created_at,
      });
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
  }, [token, profile, session, busy, pushCashflowEvent, pushScenario]);

  /**
   * F04.4's main demo: creates four real scenarios on the same shared
   * horizon (cash, installment, defer, and a goal-optimizer allocation),
   * then calls the real `POST /tools/compare-options` with all four
   * `scenario_id`s and renders the actual response through the
   * `ui.comparison` registry entry (`ComparisonTable.tsx`). Nothing here
   * invents a number: amounts/dates below are the demo's *inputs*, every
   * number shown afterward comes from the server's response.
   */
  const runComparisonDemo = useCallback(async () => {
    if (!token || !profile || !session || busy) return;
    setBusy(true);
    setError("");
    try {
      const horizon = addDays(profile.as_of, COMPARISON_HORIZON_DAYS);
      const cash = await api.simulatePurchase(token, {
        amount_vnd: 25_000_000,
        payment_type: "cash",
        purchase_date: profile.as_of,
        horizon_date: horizon,
      });
      const installment = await api.simulatePurchase(token, {
        amount_vnd: 25_000_000,
        payment_type: "installment",
        purchase_date: profile.as_of,
        horizon_date: horizon,
        term_months: 12,
        total_fees_vnd: 2_000_000,
        first_due_date: addDays(profile.as_of, 3),
      });
      const defer = await api.simulatePurchase(token, {
        amount_vnd: 25_000_000,
        payment_type: "defer",
        purchase_date: addDays(profile.as_of, 90),
        horizon_date: horizon,
      });
      const optimized = await api.optimizeGoals(token, { horizon_date: horizon });
      if (
        cash.snapshot_id !== profile.snapshot_id ||
        installment.snapshot_id !== profile.snapshot_id ||
        defer.snapshot_id !== profile.snapshot_id ||
        optimized.snapshot_id !== profile.snapshot_id
      ) {
        setError("Hồ sơ đã thay đổi. Hãy tải lại trang trước khi thử lại.");
        return;
      }
      const comparison = await api.compareOptions(token, {
        scenario_ids: [cash.scenario_id, installment.scenario_id, defer.scenario_id, optimized.scenario_id],
        horizon_date: horizon,
      });
      pushComparisonEvent({
        snapshot_id: comparison.snapshot_id,
        horizon_date: comparison.horizon_date,
        assumptions_note: comparison.assumptions_note,
        options: comparison.options,
      });
      // F06: every scenario this demo just created is real and already
      // stored server-side (each compare-options option above references
      // one by scenario_id) — offer all four as save-able plan drafts.
      pushScenario({
        scenarioId: cash.scenario_id,
        label: `Mua ${vnd(cash.result.amount_vnd)} (Trả thẳng)`,
        createdAt: cash.created_at,
      });
      pushScenario({
        scenarioId: installment.scenario_id,
        label: `Mua ${vnd(installment.result.amount_vnd)} (Trả góp)`,
        createdAt: installment.created_at,
      });
      pushScenario({
        scenarioId: defer.scenario_id,
        label: `Mua ${vnd(defer.result.amount_vnd)} (Trì hoãn)`,
        createdAt: defer.created_at,
      });
      pushScenario({
        scenarioId: optimized.scenario_id,
        label: "Tối ưu phân bổ mục tiêu",
        createdAt: optimized.created_at,
      });
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message + (cause.detail ? ` (${cause.detail})` : "")
          : "Không gọi được /tools/compare-options lúc này.",
      );
    } finally {
      setBusy(false);
    }
  }, [token, profile, session, busy, pushComparisonEvent, pushScenario]);

  /**
   * F04.4: an installment request missing `term_months`/`total_fees_vnd`/
   * `first_due_date` must 422 server-side (the engine refuses to guess a
   * fee or due date — docs/api-contract.md) rather than silently succeed.
   * This demo deliberately omits them and surfaces the resulting 422 as a
   * clear "ask the user" message instead of a silent failure.
   */
  const runMissingInstallmentDemo = useCallback(async () => {
    if (!token || !profile || !session || busy) return;
    setBusy(true);
    setError("");
    try {
      const horizon = addDays(profile.as_of, 30);
      await api.simulatePurchase(token, {
        amount_vnd: 25_000_000,
        payment_type: "installment",
        purchase_date: profile.as_of,
        horizon_date: horizon,
      });
      setError("Không mong đợi: trả góp thiếu thông tin lại được chấp nhận.");
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "invalid") {
        setError(
          "Trả góp cần biết trước kỳ hạn, tổng phí và ngày đến hạn đầu tiên trước khi tính toán — " +
            "hãy hỏi lại người dùng những thông tin này." +
            (cause.detail ? ` (${cause.detail})` : ""),
        );
      } else {
        setError(cause instanceof ApiError ? cause.message : "Không gọi được /tools/simulate-purchase lúc này.");
      }
    } finally {
      setBusy(false);
    }
  }, [token, profile, session, busy]);

  /** F04.4: a scenario_id outside this session must 404, not reveal whether it exists. */
  const runScenarioNotFoundDemo = useCallback(async () => {
    if (!token || !profile || !session || busy) return;
    setBusy(true);
    setError("");
    try {
      const horizon = addDays(profile.as_of, 30);
      const cash = await api.simulatePurchase(token, {
        amount_vnd: 5_000_000,
        payment_type: "cash",
        purchase_date: profile.as_of,
        horizon_date: horizon,
      });
      await api.compareOptions(token, {
        scenario_ids: [cash.scenario_id, "00000000-0000-0000-0000-000000000000"],
        horizon_date: horizon,
      });
      setError("Không mong đợi: so sánh với scenario không tồn tại lại thành công.");
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "not_found") {
        setError("Không tìm thấy một trong các scenario để so sánh — scenario đã hết hạn hoặc không thuộc phiên này.");
      } else {
        setError(cause instanceof ApiError ? cause.message : "Không gọi được /tools/compare-options lúc này.");
      }
    } finally {
      setBusy(false);
    }
  }, [token, profile, session, busy]);

  /** F04.4: comparing two scenarios simulated with different horizon_dates must 409, not silently compare apples to oranges. */
  const runScenarioMismatchDemo = useCallback(async () => {
    if (!token || !profile || !session || busy) return;
    setBusy(true);
    setError("");
    try {
      const horizonA = addDays(profile.as_of, 10);
      const horizonB = addDays(profile.as_of, 20);
      const first = await api.simulatePurchase(token, {
        amount_vnd: 5_000_000,
        payment_type: "cash",
        purchase_date: profile.as_of,
        horizon_date: horizonA,
      });
      const second = await api.simulatePurchase(token, {
        amount_vnd: 5_000_000,
        payment_type: "cash",
        purchase_date: profile.as_of,
        horizon_date: horizonB,
      });
      await api.compareOptions(token, {
        scenario_ids: [first.scenario_id, second.scenario_id],
        horizon_date: horizonA,
      });
      setError("Không mong đợi: so sánh hai scenario có horizon khác nhau lại thành công.");
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "conflict") {
        setError("Các scenario được chọn có horizon khác nhau — hãy mô phỏng lại cùng một horizon trước khi so sánh.");
      } else {
        setError(cause instanceof ApiError ? cause.message : "Không gọi được /tools/compare-options lúc này.");
      }
    } finally {
      setBusy(false);
    }
  }, [token, profile, session, busy]);

  const clear = useCallback(() => setEvents([]), []);

  return {
    events,
    scenarios,
    busy,
    error,
    runFinancialSummaryDemo,
    runCashPurchaseDemo,
    runComparisonDemo,
    runMissingInstallmentDemo,
    runScenarioNotFoundDemo,
    runScenarioMismatchDemo,
    clear,
  };
}
