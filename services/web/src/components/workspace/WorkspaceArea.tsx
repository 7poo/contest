import type { Profile, SafeSpend, Session } from "../../api";
import SummaryCard from "./SummaryCard";
import ActionPanel from "../ActionPanel";
import LiveWorkspaceDemo from "./LiveWorkspaceDemo";

interface WorkspaceAreaProps {
  /** F02's chat-driven safe-to-spend card; unrelated to the F04 demo below. */
  result: SafeSpend | null;
  balanceVnd: number;
  session: Session | null;
  profile: Profile | null;
  token: string | null;
}

/**
 * Container for server-derived results. The `result`/`balanceVnd` card above
 * is F02's existing chat-suggestion flow (unchanged). `LiveWorkspaceDemo`
 * below is F04's own addition: the closed component registry
 * (`registry.tsx`, ui.cashflow/ui.comparison/ui.draft/plan.committed/
 * tool.failed) plus the financial-summary card and cashflow chart+table,
 * driven by a temporary human-usable trigger since the real voice/text
 * event stream (F05) doesn't exist yet. `ui.comparison`'s actual comparison
 * table (F04.4) is out of scope here — it depends on B06's goal optimizer.
 */
export default function WorkspaceArea({ result, balanceVnd, session, profile, token }: WorkspaceAreaProps) {
  return (
    <section className="workspace" aria-label="Không gian làm việc">
      {result && (
        <>
          <SummaryCard result={result} balanceVnd={balanceVnd} />
          <ActionPanel snapshotId={result.snapshot_id} />
        </>
      )}
      <LiveWorkspaceDemo session={session} profile={profile} token={token} />
    </section>
  );
}
