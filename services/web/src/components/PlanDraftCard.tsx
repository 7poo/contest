import type { Profile } from "../api";
import type { PendingPlanDraft } from "../state/plan";
import {
  isOptimizationOptionResult,
  isPurchaseOptionResult,
  type OptimizationOptionResult,
  type PurchaseOptionResult,
} from "./workspace/payloads";
import DraftConfirmBar from "./DraftConfirmBar";

const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

const PAYMENT_LABELS: Record<string, string> = {
  cash: "Trả thẳng",
  installment: "Trả góp",
  defer: "Trì hoãn",
};

function goalName(profile: Profile, goalId: string): string {
  const match = profile.goals.find((goal) => goal.id === goalId);
  return match ? match.name : "Mục tiêu không còn trong hồ sơ";
}

/** Best-effort date fields out of a plan draft's raw `assumptions` — present
 * for a "plan" draft (the request `/tools/simulate-purchase`/`optimize-goals`
 * was called with), absent for a "restore" draft (no assumptions are stored
 * for an already-committed plan). Never invents a date that isn't there. */
function assumptionDates(assumptions: Record<string, unknown> | undefined): Array<[string, string]> {
  if (!assumptions) return [];
  const pairs: Array<[string, string]> = [];
  if (typeof assumptions.purchase_date === "string") pairs.push(["Ngày mua", assumptions.purchase_date]);
  if (typeof assumptions.horizon_date === "string") pairs.push(["Tính đến ngày", assumptions.horizon_date]);
  if (typeof assumptions.first_due_date === "string") pairs.push(["Kỳ đầu trả góp", assumptions.first_due_date]);
  if (typeof assumptions.term_months === "number") pairs.push(["Số kỳ trả góp", `${assumptions.term_months} kỳ`]);
  return pairs;
}

interface PlanDraftCardProps {
  draft: PendingPlanDraft;
  profile: Profile;
  busy: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: () => void;
}

/**
 * F06.1: shows the chosen option, fees, dates, reserve impact, affected
 * goals and the `base_version` a pending plan draft is pinned to — with
 * clearly separate cancel/confirm actions (reuses `DraftConfirmBar` from F03
 * rather than rebuilding it). Every number here is read straight from the
 * draft response (`createFromScenario`/`createFromPlan` in `state/plan.ts`);
 * nothing is recomputed client-side. Works for both draft kinds:
 *  - "plan": preview carries `scenario_kind`/`assumptions`/`note` alongside
 *    the result (F06.3's normal save-a-scenario-as-a-plan path).
 *  - "restore": preview is just the old plan's own flat result — no
 *    assumptions/note, since it was never recomputed (F06.4).
 */
export default function PlanDraftCard({ draft, profile, busy, error, onCancel, onConfirm }: PlanDraftCardProps) {
  const result = draft.kind === "plan" ? draft.planPreview?.result : draft.restorePreview;
  const assumptions = draft.kind === "plan" ? draft.planPreview?.assumptions : undefined;
  const note = draft.kind === "plan" ? draft.planPreview?.note : undefined;

  if (!result) {
    return (
      <div className="panel workspace-card" role="alert">
        <p className="warning">
          <span aria-hidden="true">⚠ </span>
          Bản nháp không có dữ liệu xem trước hợp lệ.
        </p>
        <DraftConfirmBar busy={busy} disabled onCancel={onCancel} onConfirm={onConfirm} />
      </div>
    );
  }

  const purchase: PurchaseOptionResult | null = isPurchaseOptionResult(result) ? result : null;
  const optimization: OptimizationOptionResult | null =
    !purchase && isOptimizationOptionResult(result) ? result : null;
  const label = purchase ? PAYMENT_LABELS[purchase.payment_type] ?? purchase.payment_type : "Tối ưu phân bổ mục tiêu";
  const minimumBalance = purchase ? purchase.minimum_balance_vnd : optimization?.minimum_balance_vnd ?? null;
  const violatesReserve = purchase ? purchase.reserve_shortfall_vnd > 0 : optimization !== null && !optimization.feasible;
  const dates = assumptionDates(assumptions);

  return (
    <div className="panel workspace-card plan-draft-card" aria-labelledby="plan-draft-title">
      <div className="panel-head">
        <h3 id="plan-draft-title">Xem trước kế hoạch — {label}</h3>
        <span className="demo-badge">Dựa trên hồ sơ hiện tại</span>
      </div>

      {draft.kind === "restore" && draft.previousPlanId && (
        <p>
          Khôi phục từ kế hoạch trước — xác nhận sẽ tạo một kế hoạch
          mới, kế hoạch cũ không bị thay đổi.
        </p>
      )}

      <div className="metrics">
        {purchase && (
          <>
            <div>
              <span>Số tiền mua</span>
              <strong>{vnd(purchase.amount_vnd)}</strong>
            </div>
            <div>
              <span>Tổng chi phí</span>
              <strong>{vnd(purchase.total_cost_vnd)}</strong>
            </div>
            <div>
              <span>Phí</span>
              <strong>{vnd(purchase.fees_vnd)}</strong>
            </div>
          </>
        )}
        {minimumBalance !== null && (
          <div>
            <span>Số dư thấp nhất</span>
            <strong>{vnd(minimumBalance)}</strong>
          </div>
        )}
      </div>

      {dates.length > 0 && (
        <p>
          {dates.map(([k, v]) => `${k}: ${v}`).join(" · ")}
        </p>
      )}

      <p className={violatesReserve ? "warning" : undefined} role={violatesReserve ? "alert" : undefined}>
        {violatesReserve && <span aria-hidden="true">⚠ </span>}
        {purchase
          ? violatesReserve
            ? `Vi phạm sàn dự phòng: thiếu ${vnd(purchase.reserve_shortfall_vnd)}`
            : "Không vi phạm sàn dự phòng."
          : optimization
            ? optimization.feasible
              ? "Khả thi — không vi phạm sàn dự phòng."
              : optimization.reason?.startsWith("projected cashflow already breaches the reserve floor")
                ? "Không khả thi: dòng tiền dự kiến đã thấp hơn sàn dự phòng trước khi phân bổ mục tiêu."
                : "Không khả thi với điều kiện hiện tại."
            : null}
      </p>

      {optimization && (
        <div>
          <strong>Mục tiêu ảnh hưởng:</strong>
          {Object.keys(optimization.allocation).length === 0 && optimization.unmet_goals.length === 0 ? (
            <p>Không mục tiêu nào bị ảnh hưởng.</p>
          ) : (
            <ul>
              {Object.entries(optimization.allocation).map(([goalId, amount]) => (
                <li key={`alloc-${goalId}`}>
                  {goalName(profile, goalId)}: được phân bổ {vnd(amount)}
                </li>
              ))}
              {optimization.unmet_goals.map((goal) => (
                <li key={`unmet-${goal.goal_id}`} className="warning">
                  {goal.name}: còn thiếu {vnd(goal.shortfall_remaining_vnd)}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {note && (
        <p>
          <small>Ghi chú: {note}</small>
        </p>
      )}

      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <DraftConfirmBar busy={busy} confirmLabel="Xác nhận lưu kế hoạch" onCancel={onCancel} onConfirm={onConfirm} />
    </div>
  );
}
