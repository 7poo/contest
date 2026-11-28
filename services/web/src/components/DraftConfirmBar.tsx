interface DraftConfirmBarProps {
  busy: boolean;
  disabled?: boolean;
  confirmLabel?: string;
  onCancel: () => void;
  onConfirm: () => void;
}

/**
 * Shared confirm/cancel action pair for a pending draft. Per AGENTS.md, a
 * write only ever commits after this explicit tap — "Hủy" never calls the
 * network (see callers), and "Xác nhận" is the only button wired to the
 * commit request. Both buttons disable while a request is in flight so a
 * double click can't fire two different-looking requests; the server-side
 * Idempotency-Key still protects an actual retry.
 */
export default function DraftConfirmBar({
  busy,
  disabled = false,
  confirmLabel = "Xác nhận",
  onCancel,
  onConfirm,
}: DraftConfirmBarProps) {
  return (
    <div className="action-panel-buttons">
      <button type="button" className="button-secondary" disabled={busy} onClick={onCancel}>
        Hủy
      </button>
      <button type="button" disabled={busy || disabled} aria-busy={busy} onClick={onConfirm}>
        {busy ? "Đang lưu…" : confirmLabel}
      </button>
    </div>
  );
}
