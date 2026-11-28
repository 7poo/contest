interface ActionPanelProps {
  snapshotId: string;
}

/**
 * Scaffold for the draft -> confirm action panel (F06). There is no
 * `/plans/drafts` → confirm flow wired to this view yet in this slice (F02
 * only), and the Confirm button stays disabled rather than performing any
 * write — per AGENTS.md, a write only ever happens after an explicit,
 * enabled UI confirmation tap against a real draft, never from this
 * placeholder. The explanation is given as text, not color alone, so it
 * reads correctly for color-blind users and in high-contrast mode.
 */
export default function ActionPanel({ snapshotId }: ActionPanelProps) {
  return (
    <div className="panel action-panel" aria-labelledby="action-panel-title">
      <div className="panel-head">
        <h3 id="action-panel-title">Xác nhận kế hoạch</h3>
        <span className="demo-badge">Dữ liệu demo</span>
      </div>
      <p>
        Chưa có kịch bản (scenario) nào để xác nhận trong bản này — tính năng nháp và xác nhận kế
        hoạch (draft → xác nhận → lưu) sẽ mở ở bước tiếp theo khi backend có endpoint tương ứng.
      </p>
      <div className="action-panel-buttons">
        <button type="button" disabled aria-disabled="true" className="button-secondary">
          Hủy
        </button>
        <button type="button" disabled aria-disabled="true" title={"snapshot " + snapshotId}>
          Xác nhận
        </button>
      </div>
    </div>
  );
}
