import { useEffect, useRef, type ReactNode } from "react";

interface UtilitySheetProps {
  open: boolean;
  conversations: { id: string; title: string }[];
  activeId: string | null;
  onClose: () => void;
  onNewConversation: () => void;
  onOpenConversation: (id: string) => void;
  children: ReactNode;
}

export default function UtilitySheet({
  open, conversations, activeId, onClose, onNewConversation, onOpenConversation, children,
}: UtilitySheetProps) {
  const sheetRef = useRef<HTMLElement | null>(null);
  const closeRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!open) return;
    closeRef.current?.focus();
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
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  return (
    <>
      {open && <button type="button" className="utility-backdrop" aria-label="Đóng tiện ích" onClick={onClose} />}
      <section id="chat-utility-sheet" ref={sheetRef} className="utility-sheet" role="dialog"
        aria-modal={open ? "true" : undefined} aria-labelledby="utility-title" hidden={!open}>
        <div className="utility-sheet-head">
          <div>
            <h2 id="utility-title">Tiện ích</h2>
            <p>Lịch sử và công cụ tài chính</p>
          </div>
          <button ref={closeRef} type="button" className="utility-close" aria-label="Đóng tiện ích" onClick={onClose}>×</button>
        </div>
        <div className="utility-sheet-body">
          <section className="utility-section" aria-labelledby="utility-history-title">
            <div className="utility-section-head">
              <h3 id="utility-history-title">Cuộc trò chuyện</h3>
              <button type="button" className="utility-new" onClick={onNewConversation}>+ Phiên mới</button>
            </div>
            {conversations.length ? (
              <ul className="utility-history">
                {conversations.map((item) => (
                  <li key={item.id}>
                    <button type="button" aria-current={item.id === activeId ? "page" : undefined}
                      onClick={() => onOpenConversation(item.id)}>{item.title}</button>
                  </li>
                ))}
              </ul>
            ) : <p className="utility-empty">Chưa có cuộc trò chuyện đã lưu.</p>}
          </section>
          <section className="utility-section" aria-labelledby="utility-tools-title">
            <h3 id="utility-tools-title">Công cụ tài chính</h3>
            {children}
          </section>
        </div>
      </section>
    </>
  );
}
