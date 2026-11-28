import type { SafeSpend } from "../../api";
import SummaryCard from "./SummaryCard";
import ActionPanel from "../ActionPanel";

interface WorkspaceAreaProps {
  result: SafeSpend | null;
  balanceVnd: number;
}

/**
 * Container for server-derived results. F02 only has the read-only
 * safe-to-spend card wired; the cashflow chart/comparison table and the
 * closed component registry (ui.cashflow/ui.comparison/ui.draft/
 * plan.committed/tool.failed) are F04, out of scope for this slice.
 */
export default function WorkspaceArea({ result, balanceVnd }: WorkspaceAreaProps) {
  if (!result) return null;
  return (
    <section className="workspace" aria-label="Không gian làm việc">
      <SummaryCard result={result} balanceVnd={balanceVnd} />
      <ActionPanel snapshotId={result.snapshot_id} />
    </section>
  );
}
