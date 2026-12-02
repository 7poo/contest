import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../api";
import type { MetricGroup, Profile, QueryMetricResult, Session } from "../../api";

const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

function isMonthlyResult(value: unknown, expectedMetric: "total_income" | "actual_expense", snapshotId: string): value is QueryMetricResult {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const result = value as Partial<QueryMetricResult>;
  return (
    result.metric === expectedMetric &&
    result.snapshot_id === snapshotId &&
    result.source === "ledger" &&
    result.unit === "vnd" &&
    result.group_by === "month" &&
    result.basis === "synthetic" &&
    typeof result.seed_version === "string" &&
    (result.history_scope === "seed_only" || result.history_scope === "seed_plus_confirmed_reconciliation") &&
    typeof result.period_start === "string" &&
    typeof result.period_end === "string" &&
    Array.isArray(result.groups) &&
    result.groups.length <= 120 &&
    result.groups.every(
      (group: MetricGroup) =>
        typeof group.key === "string" &&
        /^\d{4}-\d{2}$/.test(group.key) &&
        typeof group.value === "number" &&
        Number.isSafeInteger(group.value) &&
        (expectedMetric === "actual_expense" || group.value >= 0),
    )
  );
}

interface MonthlyMetricPanelProps {
  initiallyOpen?: boolean;
  session: Session | null;
  profile: Profile | null;
  token: string | null;
  refetch: () => void;
}

/** Optional L3 read path showing server-grouped monthly metrics from the synthetic ledger. */
export default function MonthlyMetricPanel({ session, profile, token, refetch, initiallyOpen = false }: MonthlyMetricPanelProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [results, setResults] = useState<{ income: QueryMetricResult; expense: QueryMetricResult } | null>(null);
  const contextRef = useRef({ sessionId: session?.session_id ?? null, snapshotId: profile?.snapshot_id ?? null, version: profile?.version ?? null });
  const requestGenerationRef = useRef(0);
  contextRef.current = {
    sessionId: session?.session_id ?? null,
    snapshotId: profile?.snapshot_id ?? null,
    version: profile?.version ?? null,
  };

  useEffect(() => {
    setResults(null);
    setError("");
  }, [session?.session_id, profile?.snapshot_id, profile?.version]);

  async function loadMetrics() {
    if (!session || !profile || !token || !session.history_start || !session.history_end || loading) return;
    const generation = ++requestGenerationRef.current;
    const context = { sessionId: session.session_id, snapshotId: profile.snapshot_id, version: profile.version };
    const period = `${session.history_start}:${session.history_end}`;
    setLoading(true);
    setError("");
    try {
      const [income, expense] = await Promise.all([
        api.queryMetric(token, {
          metric: "total_income",
          source: "ledger",
          period,
          group_by: "month",
          metric_version: "v2",
        }),
        api.queryMetric(token, {
          metric: "actual_expense",
          source: "ledger",
          period,
          group_by: "month",
          metric_version: "v2",
        }),
      ]);
      const current = contextRef.current;
      if (
        generation !== requestGenerationRef.current ||
        current.sessionId !== context.sessionId ||
        current.snapshotId !== context.snapshotId ||
        current.version !== context.version
      ) return;
      if (
        !isMonthlyResult(income, "total_income", context.snapshotId) ||
        !isMonthlyResult(expense, "actual_expense", context.snapshotId) ||
        income.groups.length !== expense.groups.length ||
        income.groups.some((group, index) => group.key !== expense.groups[index]?.key)
      ) {
        setError("Kết quả xu hướng không khớp phiên hoặc kỳ dữ liệu. Hãy tải lại rồi thử lại.");
        refetch();
        return;
      }
      setResults({ income, expense });
    } catch (cause) {
      if (generation !== requestGenerationRef.current) return;
      if (cause instanceof ApiError && cause.code === "not_found") {
        setError("Lịch sử giao dịch của phiên này chưa khả dụng.");
      } else if (cause instanceof ApiError && cause.code === "invalid") {
        setError("Khoảng thời gian xu hướng chưa hợp lệ.");
      } else {
        setError("Không tải được xu hướng thu chi. Hãy kiểm tra kết nối rồi thử lại.");
      }
    } finally {
      if (generation === requestGenerationRef.current) setLoading(false);
    }
  }

  const rows = results?.income.groups.map((income, index) => ({
    month: income.key,
    income: income.value,
    expense: results.expense.groups[index]?.value ?? 0,
  })) ?? [];

  return (
    <section className="panel workspace-card monthly-metric-panel" aria-label="Xu hướng thu chi">
      <details open={initiallyOpen}>
        <summary>Xu hướng thu chi theo tháng</summary>
        {!session?.history_start || !session.history_end ? (
          <p>Phiên này chưa có khoảng lịch sử để xem xu hướng.</p>
        ) : (
          <>
            <p>Chỉ số được tính từ lịch sử giao dịch tổng hợp, không phải giao dịch ngân hàng.</p>
            <button type="button" disabled={loading || !token || !profile} onClick={() => void loadMetrics()}>
              {loading ? "Đang tính xu hướng…" : results ? "Tải lại xu hướng" : "Xem thu chi 12 tháng"}
            </button>
            {error && <p role="alert" className="error">{error}</p>}
            {results && (
              <>
                <p className="metric-provenance" role="note" aria-label="Nguồn chỉ số">
                  {results.income.period_start} – {results.income.period_end} · Dữ liệu giả lập · {historyScopeLabel(results.income.history_scope)}
                </p>
                <div className="metric-month-list" role="table" aria-label="Thu và chi theo tháng">
                  <div className="metric-month-row metric-month-row--head" role="row">
                    <span role="columnheader">Tháng</span>
                    <span role="columnheader">Thu</span>
                    <span role="columnheader">Chi cá nhân</span>
                  </div>
                  {rows.map((row) => (
                    <div className="metric-month-row" role="row" key={row.month}>
                      <span role="cell">{row.month}</span>
                      <span role="cell"><small aria-hidden="true">Thu nhập</small><strong>{vnd(row.income)}</strong></span>
                      <span role="cell"><small aria-hidden="true">Chi cá nhân</small><strong>{vnd(row.expense)}</strong></span>
                    </div>
                  ))}
                </div>
              </>
            )}
          </>
        )}
      </details>
    </section>
  );
}

function historyScopeLabel(scope: QueryMetricResult["history_scope"]): string {
  return scope === "seed_plus_confirmed_reconciliation"
    ? "có dòng đối soát đã xác nhận"
    : "từ lịch sử giao dịch mẫu";
}
