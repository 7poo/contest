import type { CashflowEventSummary } from "./payloads";

const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

interface FinancialSummaryCardProps {
  snapshotId: string;
  reserveVnd: number;
  horizonDate: string;
  summary: CashflowEventSummary;
}

/**
 * F04.2: balance / reserve / available / shortfall, read straight from a
 * real `POST /tools/financial-summary` response (via `ui.cashflow`'s
 * `summary` field). Formats with `Intl.NumberFormat('vi-VN')` + "đ" and
 * never recomputes a money figure — every `<strong>` below is exactly the
 * number the server sent.
 */
export default function FinancialSummaryCard({ snapshotId, reserveVnd, horizonDate, summary }: FinancialSummaryCardProps) {
  const overReserve = summary.shortfall_vnd > 0;
  return (
    <div className="panel workspace-card" data-snapshot-id={snapshotId}>
      <div className="panel-head">
        <h2>Tổng quan tài chính đến {horizonDate}</h2>
      </div>
      <p>Hồ sơ cập nhật đến {summary.as_of}.</p>
      <div className="metrics">
        <div>
          <span>Số dư hiện tại</span>
          <strong>{vnd(summary.balance_vnd)}</strong>
        </div>
        <div>
          <span>Sàn dự phòng</span>
          <strong>{vnd(reserveVnd)}</strong>
          <small>Mức tối thiểu cần giữ lại, không phải một khoản chi</small>
        </div>
        <div>
          <span>Có thể chi an toàn</span>
          <strong>{vnd(summary.available_vnd)}</strong>
        </div>
        <div>
          <span>Số dư thấp nhất</span>
          <strong>{vnd(summary.minimum_balance_vnd)}</strong>
        </div>
      </div>
      {overReserve && (
        <p className="warning" role="alert">
          <span aria-hidden="true">⚠ </span>
          Thiếu so với sàn dự phòng: {vnd(summary.shortfall_vnd)}
        </p>
      )}
    </div>
  );
}
