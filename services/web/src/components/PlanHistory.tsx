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

function formatCreatedAt(value: string): string {
  const createdAt = new Date(value);
  if (Number.isNaN(createdAt.getTime())) return value;
  return new Intl.DateTimeFormat("vi-VN", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "Asia/Ho_Chi_Minh",
  }).format(createdAt);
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
 * Plan history reads straight from `GET /plans` — never from
 * anything this module computes. Each row offers a restore draft,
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
            <strong>{planLabel(plan)}</strong> · Đã lưu {formatCreatedAt(plan.created_at)}
          </span>
          <button type="button" className="button-secondary" disabled={restoreDisabled} onClick={() => onRestore(plan.id)}>
            Tạo bản nháp từ phương án này
          </button>
        </li>
      ))}
    </ul>
  );
}
