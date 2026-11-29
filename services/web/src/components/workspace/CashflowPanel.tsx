import { isCashflowEventPayload } from "./payloads";
import FinancialSummaryCard from "./FinancialSummaryCard";
import ScenarioSummaryCard from "./ScenarioSummaryCard";
import CashflowChart from "./CashflowChart";

interface CashflowPanelProps {
  payload: unknown;
}

/**
 * The `ui.cashflow` registry renderer (the one real renderer this slice
 * wires up — F04.2/F04.3). Validates `payload` with `isCashflowEventPayload`
 * before touching it (untrusted input at the boundary); an invalid payload
 * is rejected and rendered as a visible notice instead of guessed at.
 *
 * Shows the summary card and/or scenario card (whichever the source tool
 * provided) plus the chart+table underneath, all reading the *same*
 * `snapshot_id` and `series[]` — nothing here recomputes a money figure.
 */
export default function CashflowPanel({ payload }: CashflowPanelProps) {
  if (!isCashflowEventPayload(payload)) {
    return (
      <div className="panel workspace-card" role="alert">
        <p className="warning">
          <span aria-hidden="true">⚠ </span>
          Dữ liệu ui.cashflow không hợp lệ, đã bị bỏ qua.
        </p>
      </div>
    );
  }
  return (
    <div className="workspace-cashflow-panel">
      {payload.source === "financial_summary" && (
        <FinancialSummaryCard
          snapshotId={payload.snapshot_id}
          reserveVnd={payload.reserve_vnd}
          horizonDate={payload.horizon_date}
          summary={payload.summary}
        />
      )}
      {payload.source === "simulate_purchase" && (
        <ScenarioSummaryCard snapshotId={payload.snapshot_id} scenario={payload.scenario} />
      )}
      <CashflowChart snapshotId={payload.snapshot_id} reserveVnd={payload.reserve_vnd} series={payload.series} />
    </div>
  );
}
