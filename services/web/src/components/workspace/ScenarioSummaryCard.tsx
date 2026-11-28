import type { CashflowEventScenario } from "./payloads";

const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

const PAYMENT_LABELS: Record<string, string> = {
  cash: "Trả thẳng",
  installment: "Trả góp",
  defer: "Trì hoãn",
};

interface ScenarioSummaryCardProps {
  snapshotId: string;
  scenario: CashflowEventScenario;
}

/**
 * Scenario half of `ui.cashflow` when the payload came from
 * `POST /tools/simulate-purchase` (via `ScenarioResult.result`) instead of
 * `financial-summary`. Same rule as `FinancialSummaryCard`: every number is
 * read straight from the server's `result`, never recomputed here.
 */
export default function ScenarioSummaryCard({ snapshotId, scenario }: ScenarioSummaryCardProps) {
  const violatesReserve = scenario.reserve_shortfall_vnd > 0;
  const label = PAYMENT_LABELS[scenario.payment_type] ?? scenario.payment_type;
  return (
    <div className="panel workspace-card" data-snapshot-id={snapshotId}>
      <div className="panel-head">
        <h2>Mô phỏng mua hàng — {label}</h2>
      </div>
      <div className="metrics">
        <div>
          <span>Số tiền mua</span>
          <strong>{vnd(scenario.amount_vnd)}</strong>
        </div>
        <div>
          <span>Tổng chi phí</span>
          <strong>{vnd(scenario.total_cost_vnd)}</strong>
        </div>
        <div>
          <span>Phí</span>
          <strong>{vnd(scenario.fees_vnd)}</strong>
        </div>
        <div>
          <span>Số dư thấp nhất</span>
          <strong>{vnd(scenario.minimum_balance_vnd)}</strong>
        </div>
      </div>
      {violatesReserve && (
        <p className="warning" role="alert">
          <span aria-hidden="true">⚠ </span>
          Vi phạm sàn dự phòng: thiếu {vnd(scenario.reserve_shortfall_vnd)}
        </p>
      )}
    </div>
  );
}
