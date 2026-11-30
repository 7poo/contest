import {
  isCompareOptionsEventPayload,
  isAgentWorkflowForecast,
  isPurchaseOptionResult,
  type CompareOptionsEventOption,
  type OptimizationOptionResult,
  type PurchaseOptionResult,
} from "./payloads";

const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

const PAYMENT_LABELS: Record<string, string> = {
  cash: "Trả thẳng",
  installment: "Trả góp",
  defer: "Trì hoãn",
};

interface ComparisonTableProps {
  payload: unknown;
}

function optionLabel(result: PurchaseOptionResult | OptimizationOptionResult): string {
  if (isPurchaseOptionResult(result)) {
    return PAYMENT_LABELS[result.payment_type] ?? result.payment_type;
  }
  return "Tối ưu phân bổ mục tiêu";
}

/**
 * Human-readable assumptions/data-source line for one compared option.
 * Every value comes straight from `option.assumptions` (the raw request the
 * scenario was created from) or `option.scenario_id`/`created_at` — nothing
 * here is computed, only picked out of fields the server already returned.
 */
function assumptionsText(option: CompareOptionsEventOption): string {
  const a = option.assumptions;
  if (isPurchaseOptionResult(option.result)) {
    const parts = [
      typeof a.amount_vnd === "number" ? `số tiền ${vnd(a.amount_vnd)}` : null,
      typeof a.purchase_date === "string" ? `mua ngày ${a.purchase_date}` : null,
      typeof a.term_months === "number" ? `${a.term_months} kỳ trả góp` : null,
      typeof a.total_fees_vnd === "number" ? `phí trả góp ${vnd(a.total_fees_vnd)}` : null,
      typeof a.first_due_date === "string" ? `kỳ đầu ${a.first_due_date}` : null,
    ].filter((part): part is string => part !== null);
    return (
      (parts.length > 0 ? parts.join(", ") : "không có giả định bổ sung") +
      " — nguồn: /tools/simulate-purchase"
    );
  }
  const goalCount = Array.isArray(a.goal_ids) ? a.goal_ids.length : null;
  return (
    (goalCount !== null ? `tối ưu ${goalCount} mục tiêu trong hồ sơ hiện tại` : "tối ưu mục tiêu trong hồ sơ hiện tại") +
    " — nguồn: /tools/optimize-goals"
  );
}

function forecastProvenanceText(option: CompareOptionsEventOption): string | null {
  const rawForecast = option.assumptions.forecast;
  if (!isAgentWorkflowForecast(rawForecast)) return null;
  const trainingMonths = rawForecast.training_months.join(", ");
  const historyScope =
    rawForecast.history_scope === "seed_plus_confirmed_reconciliation"
      ? "Có thêm các dòng đối soát đã xác nhận trong kỳ dữ liệu."
      : rawForecast.history_scope === "seed_only"
        ? "Kỳ dữ liệu chỉ gồm lịch sử seed."
        : "";
  return `Dữ liệu dự báo là tổng hợp, lấy đến ${rawForecast.cutoff}. Phương pháp dùng trung vị của ba tháng đầy đủ gần nhất (${trainingMonths}); kết quả chưa được hiệu chỉnh bằng dữ liệu thực.${historyScope ? ` ${historyScope}` : ""}`;
}

/**
 * F04.4: the `ui.comparison` registry renderer. Validates `payload` with
 * `isCompareOptionsEventPayload` before touching it — same untrusted-input
 * boundary rule `CashflowPanel` follows for `ui.cashflow` — and renders a
 * real `POST /tools/compare-options` response as a table of total
 * fees/cost, minimum balance, reserve-floor violation, unmet goals, and the
 * assumptions/data source for each compared option, per F04.4 in
 * docs/release-plan-fe.md. Every number below is read straight from
 * `option.result`/`option.assumptions`; nothing here recomputes a fee,
 * balance, or allocation.
 */
export default function ComparisonTable({ payload }: ComparisonTableProps) {
  if (!isCompareOptionsEventPayload(payload)) {
    return (
      <div className="panel workspace-card" role="alert">
        <p className="warning">
          <span aria-hidden="true">⚠ </span>
          Dữ liệu ui.comparison không hợp lệ, đã bị bỏ qua.
        </p>
      </div>
    );
  }
  const forecastProvenance = payload.options.length > 0 ? forecastProvenanceText(payload.options[0]) : null;

  return (
    <div className="panel workspace-card workspace-comparison" data-snapshot-id={payload.snapshot_id}>
      <div className="panel-head">
        <h2>So sánh phương án đến {payload.horizon_date}</h2>
      </div>
      {forecastProvenance && (
        <p className="forecast-provenance" role="note" aria-label="Nguồn dự báo">
          {forecastProvenance}
        </p>
      )}
      <div style={{ overflowX: "auto" }}>
        <table className="cashflow-table" aria-label="Bảng so sánh phương án">
          <caption className="visually-hidden">
            Bảng so sánh các phương án đã mô phỏng đến {payload.horizon_date}
          </caption>
          <thead>
            <tr>
              <th scope="col">Phương án</th>
              <th scope="col">Tổng phí</th>
              <th scope="col">Số dư thấp nhất</th>
              <th scope="col">Vi phạm sàn dự phòng</th>
              <th scope="col">Mục tiêu chưa đạt</th>
              <th scope="col">Giả định &amp; nguồn dữ liệu</th>
            </tr>
          </thead>
          <tbody>
            {payload.options.map((option) => {
              const purchase = isPurchaseOptionResult(option.result) ? option.result : null;
              const optimization = purchase ? null : (option.result as OptimizationOptionResult);
              const violatesReserve = purchase
                ? purchase.reserve_shortfall_vnd > 0
                : optimization !== null && !optimization.feasible;
              const minimumBalance = purchase ? purchase.minimum_balance_vnd : (optimization as OptimizationOptionResult).minimum_balance_vnd;
              return (
                <tr key={option.scenario_id}>
                  <td>{optionLabel(option.result)}</td>
                  <td>{purchase ? vnd(purchase.fees_vnd) : "–"}</td>
                  <td>{vnd(minimumBalance)}</td>
                  <td className={violatesReserve ? "warning" : undefined}>
                    {purchase
                      ? violatesReserve
                        ? `Thiếu ${vnd(purchase.reserve_shortfall_vnd)}`
                        : "Không"
                      : violatesReserve
                        ? (optimization as OptimizationOptionResult).reason ?? "Không khả thi"
                        : "Không"}
                  </td>
                  <td>
                    {optimization
                      ? optimization.unmet_goals.length === 0
                        ? "Không"
                        : optimization.unmet_goals
                            .map((goal) => `${goal.name}: thiếu ${vnd(goal.shortfall_remaining_vnd)}`)
                            .join("; ")
                      : "–"}
                  </td>
                  <td>
                    {assumptionsText(option)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p>
        <small>{payload.assumptions_note}</small>
      </p>
    </div>
  );
}
