import { useEffect, useRef, useState, type ReactNode } from "react";

interface UtilitySheetProps {
  open: boolean;
  conversations: { id: string; title: string }[];
  activeId: string | null;
  onClose: () => void;
  onNewConversation: () => void;
  onOpenConversation: (id: string) => void;
  onDeleteConversation: (id: string) => Promise<boolean>;
  busy: boolean;
  children?: ReactNode;
}

export default function UtilitySheet({
  open, conversations, activeId, onClose, onNewConversation, onOpenConversation, onDeleteConversation, busy, children,
}: UtilitySheetProps) {
  const sheetRef = useRef<HTMLElement | null>(null);
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  useEffect(() => { if (!open) setDeleteError(""); }, [open]);
  useEffect(() => {
    if (!open) return;
    closeRef.current?.focus({ preventScroll: true });
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab" || !sheetRef.current) return;
      const controls = Array.from(sheetRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), select:not([disabled]), input:not([disabled]), textarea:not([disabled]), summary, [tabindex="0"]',
      )).filter((item) => item.getClientRects().length > 0);
      if (!controls.length) return;
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, onClose]);

  return (
    <>
      <button
        type="button"
        className={"utility-backdrop" + (open ? " utility-backdrop--visible" : "")}
        aria-label="Đóng lịch sử hoạt động"
        aria-hidden={!open}
        tabIndex={open ? 0 : -1}
        onClick={onClose}
      />
      <section
        id="chat-utility-sheet"
        ref={sheetRef}
        className={"utility-sheet" + (open ? " utility-sheet--visible" : "")}
        role="dialog"
        aria-hidden={!open}
        inert={!open}
        aria-modal={open ? "true" : undefined}
        aria-labelledby="utility-title"
      >
        <div className="utility-sheet-handle" aria-hidden="true" />
        <div className="utility-sheet-head">
          <h2 id="utility-title">Lịch sử hoạt động</h2>
          <button ref={closeRef} type="button" className="utility-close" aria-label="Đóng tiện ích" onClick={onClose}>×</button>
        </div>
        <div className="utility-sheet-body">
          <section className="utility-section" aria-labelledby="utility-history-title">
            <div className="utility-section-head">
              <h3 id="utility-history-title">Cuộc trò chuyện</h3>
            </div>
            {conversations.length ? (
              <ul className="utility-history">
                {conversations.map((item) => (
                  <li key={item.id}>
                    <div className="utility-history-row">
                    <button className="utility-history-open" type="button" disabled={deleting} aria-current={item.id === activeId ? "page" : undefined}
                      onClick={() => onOpenConversation(item.id)}>{item.title}</button>
                    <button className="utility-history-delete" type="button" disabled={busy || deleting}
                      aria-label={`Xóa cuộc trò chuyện: ${item.title}`}
                      onClick={() => {
                        setDeleting(true);
                        setDeleteError("");
                        void onDeleteConversation(item.id).then((success) => {
                          if (!success) setDeleteError("Không xóa được cuộc trò chuyện. Hãy thử lại.");
                        }).catch(() => setDeleteError("Không xóa được cuộc trò chuyện. Hãy thử lại."))
                          .finally(() => setDeleting(false));
                      }}>×</button>
                    </div>
                  </li>
                ))}
              </ul>
            ) : <p className="utility-empty">Chưa có cuộc trò chuyện đã lưu.</p>}
            {deleteError && <p className="utility-delete-error" role="alert">{deleteError}</p>}
            <button type="button" className="utility-new" disabled={deleting} onClick={onNewConversation}>
              <span aria-hidden="true">＋</span> Trò chuyện mới
            </button>
          </section>
          <section className="utility-section" aria-labelledby="utility-tools-title">
            <h3 id="utility-tools-title">Tiện ích tài chính</h3>
            {children}
          </section>
        </div>
      </section>
    </>
  );
}
