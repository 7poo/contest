import type { Plan } from "../api";
import { isPurchaseOptionResult } from "./workspace/payloads";

const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

const PAYMENT_LABELS: Record<string, string> = {
  cash: "Trả thẳng",
  installment: "Trả góp",
  defer: "Trì hoãn",
};

function planLabel(plan: Plan): string {
  if (isPurchaseOptionResult(plan.result)) {
    return PAYMENT_LABELS[plan.result.payment_type] ?? plan.result.payment_type;
  }
  return "Tối ưu phân bổ mục tiêu";
}

interface PlanHistoryProps {
  plans: Plan[];
  /** True while another draft is pending or a request is in flight — F06.4
   * restoring is a new draft like any other, so only one can be pending
   * at a time (same rule the plan-draft flow already enforces). */
  restoreDisabled: boolean;
  onRestore: (planId: string) => void;
}

/**
 * F06.3/F06.4: plan history read straight from `GET /plans` — never from
 * anything this module computes. Each row offers "Khôi phục" (F06.4),
 * which only ever creates a new *pending* restore draft; the caller still
 * has to go through the same explicit preview + confirm tap before a new
 * plan actually appends (see `PlanDraftCard`/`state/plan.ts`). A restored
 * plan's `previous_plan_id` lineage is shown, but the original row it
 * points at is never itself touched (plans are append-only).
 */
export default function PlanHistory({ plans, restoreDisabled, onRestore }: PlanHistoryProps) {
  if (plans.length === 0) {
    return <p>Chưa có kế hoạch nào được xác nhận.</p>;
  }
  // Newest first for display; GET /plans itself returns oldest-first.
  const ordered = [...plans].reverse();
  return (
    <ul className="plan-history-list">
      {ordered.map((plan) => (
        <li key={plan.id} className="plan-history-item">
          <span>
            <strong>{planLabel(plan)}</strong> · v{plan.version} · tạo lúc {plan.created_at}
            {plan.previous_plan_id && <> · nối tiếp #{plan.previous_plan_id.slice(0, 8)}…</>}
          </span>
          <button type="button" className="button-secondary" disabled={restoreDisabled} onClick={() => onRestore(plan.id)}>
            Khôi phục phương án này
          </button>
        </li>
      ))}
    </ul>
  );
}
