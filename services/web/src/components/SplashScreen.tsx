import Mascot from "./Mascot";

interface SplashScreenProps {
  /** No bearer stored yet; the user must tap to start (no auto-session). */
  hasSession: boolean;
  /** True while a real POST /demo/session or GET /profile request is in flight. */
  connecting: boolean;
  error: string;
  onStart: () => void;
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
  onRetry,
}: SplashScreenProps) {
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
            onClick={() => (hasSession ? onRetry() : onStart())}
          >
            Thử lại
          </button>
        </div>
      )}
      {!connecting && !error && !hasSession && (
        <>
          <p>Cùng xem dòng tiền và cân nhắc các lựa chọn tài chính của bạn.</p>
          <button type="button" onClick={onStart}>
            Tạo phiên demo
          </button>
        </>
      )}
    </section>
  );
}
