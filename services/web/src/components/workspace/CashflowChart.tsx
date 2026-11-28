import { useId } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { CashPoint } from "../../api";

const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";
const vndCompact = (amount: number) => new Intl.NumberFormat("vi-VN", { notation: "compact" }).format(amount);

interface CashflowChartProps {
  snapshotId: string;
  reserveVnd: number;
  series: CashPoint[];
}

/**
 * F04.3: plots exactly the `series[]` the server returned (from
 * `financial-summary` or `simulate-purchase`'s `result.series[]`) — date
 * axis, VND axis, a reserve floor reference line. This component does no
 * money arithmetic itself; `vnd()`/`vndCompact()` only format numbers that
 * are already in `series`/`reserveVnd`.
 *
 * An accessible `<table>` with the same rows renders directly below the
 * chart (not instead of it), so the same numbers are readable without
 * relying on the SVG chart (screen reader, print, or chart-rendering
 * failure).
 */
export default function CashflowChart({ snapshotId, reserveVnd, series }: CashflowChartProps) {
  const tableId = useId();

  if (series.length === 0) {
    return (
      <div className="panel workspace-card" data-snapshot-id={snapshotId}>
        <p>Không có dữ liệu chuỗi ngày để vẽ biểu đồ.</p>
      </div>
    );
  }

  const chartLabel =
    `Biểu đồ số dư từ ${series[0].date} đến ${series[series.length - 1].date}, ` +
    `sàn dự phòng ${vnd(reserveVnd)}. Xem bảng số liệu bên dưới để đọc từng giá trị.`;

  return (
    <div className="panel workspace-card workspace-chart" data-snapshot-id={snapshotId}>
      <div className="panel-head">
        <h3>Dòng tiền theo ngày</h3>
      </div>
      <div className="chart-wrap" role="img" aria-label={chartLabel}>
        <ResponsiveContainer width="100%" height={240}>
          <LineChart data={series} margin={{ top: 8, right: 16, left: 4, bottom: 8 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--color-border)" />
            <XAxis dataKey="date" tick={{ fontSize: 11 }} minTickGap={24} />
            <YAxis tickFormatter={(value) => vndCompact(Number(value))} width={56} tick={{ fontSize: 11 }} />
            <Tooltip formatter={(value) => vnd(Number(value))} labelFormatter={(label) => String(label)} />
            <ReferenceLine
              y={reserveVnd}
              stroke="#a00061"
              strokeDasharray="4 4"
              label={{ value: "Sàn dự phòng", position: "insideTopRight", fill: "#a00061", fontSize: 11 }}
            />
            <Line
              type="stepAfter"
              dataKey="balance_vnd"
              name="Số dư"
              stroke="var(--color-primary)"
              strokeWidth={2}
              dot={false}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <table id={tableId} className="cashflow-table" aria-label="Bảng số liệu dòng tiền theo ngày">
        <caption className="visually-hidden">
          Bảng số liệu dòng tiền theo ngày — cùng số với biểu đồ phía trên, snapshot {snapshotId}
        </caption>
        <thead>
          <tr>
            <th scope="col">Ngày</th>
            <th scope="col">Số dư</th>
            <th scope="col">Chênh lệch so với sàn dự phòng</th>
          </tr>
        </thead>
        <tbody>
          {series.map((point, index) => (
            // A purchase scenario can put two points on the same calendar
            // date (balance just before and just after the purchase), so
            // `date` alone isn't a unique key -- the index disambiguates
            // without affecting what's rendered.
            <tr key={`${point.date}-${index}`}>
              <td>{point.date}</td>
              <td>{vnd(point.balance_vnd)}</td>
              <td className={point.reserve_gap_vnd < 0 ? "warning" : undefined}>{vnd(point.reserve_gap_vnd)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
