import type { Profile, Session } from "../../api";
import { useLiveWorkspaceDemo } from "./useLiveWorkspaceDemo";
import { renderUiComponentEvent } from "./registry";

interface LiveWorkspaceDemoProps {
  session: Session | null;
  profile: Profile | null;
  token: string | null;
}

/**
 * F04 verification trigger, explicitly NOT the final UX. Real voice/text
 * triggering of these tools is F05 (blocked on the AI realtime track) — a
 * human can use the buttons below today to call the real
 * `/tools/financial-summary`, `/tools/simulate-purchase`,
 * `/tools/optimize-goals` and `/tools/compare-options` endpoints and see
 * their real responses rendered through the same closed registry
 * (`registry.tsx`, F04.1) a future event stream will use. The last three
 * buttons are F04.4's comparison table plus its 422/404/409 error-surfacing
 * checks (docs/release-plan-fe.md F04.4).
 */
export default function LiveWorkspaceDemo({ session, profile, token }: LiveWorkspaceDemoProps) {
  const demo = useLiveWorkspaceDemo(session, profile, token);
  if (!session || !profile || !token) return null;

  return (
    <section className="panel workspace-demo" aria-label="Thử nghiệm workspace">
      <div className="panel-head">
        <h3>Thử nghiệm trực tiếp (F04)</h3>
        <span className="demo-badge">Nút tạm thế cho giọng nói/chat — F05 chưa có</span>
      </div>
      <p>
        Các nút dưới đây gọi thẳng tool thật trên backend thật (không phải số giả lập ở trình duyệt) và hiển thị kết quả qua
        registry component đóng (<code>ui.cashflow</code> / <code>ui.comparison</code>).
      </p>
      <div className="action-panel-buttons">
        <button
          type="button"
          className="button-secondary"
          disabled={demo.busy}
          aria-busy={demo.busy}
          onClick={() => void demo.runFinancialSummaryDemo()}
        >
          Xem tổng quan tài chính
        </button>
        <button type="button" disabled={demo.busy} aria-busy={demo.busy} onClick={() => void demo.runCashPurchaseDemo()}>
          Mô phỏng mua 25.000.000 đ (trả thẳng)
        </button>
        <button type="button" disabled={demo.busy} aria-busy={demo.busy} onClick={() => void demo.runComparisonDemo()}>
          So sánh cash / trả góp / trì hoãn / tối ưu mục tiêu
        </button>
        <button
          type="button"
          className="button-secondary"
          disabled={demo.busy}
          aria-busy={demo.busy}
          onClick={() => void demo.runMissingInstallmentDemo()}
        >
          Thử trả góp thiếu thông tin (422)
        </button>
        <button
          type="button"
          className="button-secondary"
          disabled={demo.busy}
          aria-busy={demo.busy}
          onClick={() => void demo.runScenarioNotFoundDemo()}
        >
          Thử scenario không tồn tại (404)
        </button>
        <button
          type="button"
          className="button-secondary"
          disabled={demo.busy}
          aria-busy={demo.busy}
          onClick={() => void demo.runScenarioMismatchDemo()}
        >
          Thử horizon không khớp (409)
        </button>
        {demo.events.length > 0 && (
          <button type="button" className="button-secondary" disabled={demo.busy} onClick={demo.clear}>
            Xóa kết quả
          </button>
        )}
      </div>
      {demo.error && (
        <p role="alert" className="error">
          {demo.error}
        </p>
      )}
      <div className="workspace-demo-events">
        {demo.events.map((event) => {
          const { rendered, accepted } = renderUiComponentEvent(event);
          // Closed registry (F04.1): a type outside the allowlist is
          // rejected silently — never rendered, never echoed as an error
          // that might repeat attacker-controlled text.
          return accepted ? rendered : null;
        })}
      </div>
    </section>
  );
}
