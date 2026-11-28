export type PlaceholderUiType = "ui.comparison" | "ui.draft" | "plan.committed";

const LABELS: Record<PlaceholderUiType, string> = {
  "ui.comparison": "Bảng so sánh phương án (F04.4, cần goal optimizer B06) chưa có trong bản này.",
  "ui.draft": "Thẻ nháp kế hoạch (F06) chưa có trong bản này.",
  "plan.committed": "Thẻ kế hoạch đã xác nhận (F06) chưa có trong bản này.",
};

interface PlaceholderCardProps {
  type: PlaceholderUiType;
}

/**
 * `ui.comparison`/`ui.draft`/`plan.committed` are allowlisted (closed
 * registry, F04.1) but not implemented by this slice — F04.4 depends on
 * B06's goal optimizer (in progress in parallel) and F06 depends on the
 * draft/confirm UI. Kept as a real registry entry rather than left out, so
 * the allowlist stays the exact 5-type closed set this task and
 * `events.py`'s `UI_TYPES` both define, and a later slice only swaps this
 * placeholder for a real renderer instead of widening the allowlist.
 */
export default function PlaceholderCard({ type }: PlaceholderCardProps) {
  return (
    <div className="panel workspace-card">
      <p>{LABELS[type]}</p>
    </div>
  );
}
