import type { SafeSpend } from "../../api";

const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

interface SummaryCardProps {
  result: SafeSpend;
  balanceVnd: number;
}

/**
 * Renders only numbers the server already computed (financial-summary-style
 * card: balance, reserve, available, shortfall). This component formats with
 * Intl.NumberFormat('vi-VN') + "đ" — it never recomputes a money figure.
 */
export default function SummaryCard({ result, balanceVnd }: SummaryCardProps) {
  const overReserve = result.shortfall_vnd > 0;
  return (
    <div className="panel workspace-card" data-snapshot-id={result.snapshot_id}>
      <div className="panel-head">
        <h2>Tổng quan đến {result.horizon_date}</h2>
      </div>
      <div className="metrics">
        <div>
          <span>Số dư hiện tại</span>
          <strong>{vnd(balanceVnd)}</strong>
        </div>
        <div>
          <span>Sàn dự phòng</span>
          <strong>{vnd(result.reserve_vnd)}</strong>
          <small>Mức tối thiểu cần giữ lại, không phải một khoản chi</small>
        </div>
        <div>
          <span>Có thể chi an toàn</span>
          <strong>{vnd(result.available_vnd)}</strong>
        </div>
        <div>
          <span>Số dư thấp nhất</span>
          <strong>{vnd(result.minimum_balance_vnd)}</strong>
        </div>
      </div>
      {overReserve && (
        <p className="warning" role="alert">
          <span aria-hidden="true">⚠ </span>
          Thiếu so với sàn dự phòng: {vnd(result.shortfall_vnd)}
        </p>
      )}
    </div>
  );
}
