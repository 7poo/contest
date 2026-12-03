import { useEffect, useRef, type ReactNode } from "react";

interface UtilitySheetProps {
  open: boolean;
  onClose: () => void;
  children?: ReactNode;
}

export default function UtilitySheet({
  open, onClose, children,
}: UtilitySheetProps) {
  const sheetRef = useRef<HTMLElement | null>(null);
  const closeRef = useRef<HTMLButtonElement | null>(null);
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
        aria-label="Đóng tiện ích"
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
          <h2 id="utility-title">Tiện ích</h2>
          <button ref={closeRef} type="button" className="utility-close" aria-label="Đóng tiện ích" onClick={onClose}>×</button>
        </div>
        <div className="utility-sheet-body">
          <section className="utility-section" aria-labelledby="utility-tools-title">
            <h3 id="utility-tools-title">Tiện ích tài chính</h3>
            {children}
          </section>
        </div>
      </section>
    </>
  );
}
