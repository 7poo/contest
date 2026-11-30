import Mascot from "./Mascot";
import { useState } from "react";
import { DEMO_PEOPLE, DEMO_RELATIONSHIP_GROUP, type DemoProfileId } from "../demo/people";

interface SplashScreenProps {
  /** No bearer stored yet; the user must tap to start (no auto-session). */
  hasSession: boolean;
  /** True while a real POST /demo/session or GET /profile request is in flight. */
  connecting: boolean;
  error: string;
  onStart: (profileId: DemoProfileId) => void;
  onStartExpanded: (profileId: DemoProfileId) => void;
  onRetry: () => void;
}

/**
 * Connecting/loading state always reflects a real session-creation or
 * profile-fetch request in flight — never a fake timed delay (see
 * docs/release-plan-fe.md F02.2). `connecting` is driven by
 * src/state/session.ts's actual fetch lifecycle, not a timer.
 */
export default function SplashScreen({
  hasSession,
  connecting,
  error,
  onStart,
  onStartExpanded,
  onRetry,
}: SplashScreenProps) {
  const [requestedLedgerVariant, setRequestedLedgerVariant] = useState<"classic" | "expanded">("classic");
  const [selectedProfileId, setSelectedProfileId] = useState<DemoProfileId>("standard");

  return (
    <section className="splash" role="status" aria-live="polite">
      <Mascot size={96} mood={connecting ? "processing" : "idle"} />
      <h1>FinTwin Live</h1>
      <p>Trợ lý tài chính cá nhân của bạn</p>
      {connecting && <p className="splash-status">Đang kết nối phiên demo…</p>}
      {!connecting && error && (
        <div className="splash-error">
          <p role="alert">{error}</p>
          <button
            type="button"
            onClick={() => {
              if (hasSession) onRetry();
              else if (requestedLedgerVariant === "expanded") onStartExpanded(selectedProfileId);
              else onStart(selectedProfileId);
            }}
          >
            Thử lại
          </button>
        </div>
      )}
      {!connecting && !error && !hasSession && (
        <>
          <p>Cùng xem dòng tiền và cân nhắc các lựa chọn tài chính của bạn.</p>
          <label className="splash-profile-field">
            Nhân vật demo
            <select
              aria-label="Nhân vật demo"
              value={selectedProfileId}
              onChange={(event) => setSelectedProfileId(event.target.value as DemoProfileId)}
            >
              {DEMO_PEOPLE.map((person) => (
                <option key={person.profileId} value={person.profileId}>
                  {person.name} · {person.profileLabel}
                </option>
              ))}
            </select>
          </label>
          <p className="splash-status">
            {DEMO_RELATIONSHIP_GROUP.label}: An, Bình, Chi và Dũng là bạn trong cùng nhóm demo.
            Mỗi phiên chỉ dùng hồ sơ của nhân vật đang chọn.
          </p>
          <button
            type="button"
            onClick={() => {
              setRequestedLedgerVariant("classic");
              onStart(selectedProfileId);
            }}
          >
            Tạo phiên demo
          </button>
          <button
            type="button"
            className="button-secondary"
            onClick={() => {
              setRequestedLedgerVariant("expanded");
              onStartExpanded(selectedProfileId);
            }}
          >
            Bắt đầu demo chia hóa đơn
          </button>
          <p className="splash-status">Dùng lịch sử giao dịch tổng hợp mở rộng để lập và xác nhận phân bổ.</p>
        </>
      )}
    </section>
  );
}
