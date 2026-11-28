import type { PlansListResponse, Profile, Receipt, SafeSpend, Session } from "../../api";
import SummaryCard from "./SummaryCard";
import ActionPanel from "../ActionPanel";
import LiveWorkspaceDemo from "./LiveWorkspaceDemo";
import PlanDraftFlow from "../PlanDraftFlow";
import { useLiveWorkspaceDemo } from "./useLiveWorkspaceDemo";

interface WorkspaceAreaProps {
  /** F02's chat-driven safe-to-spend card; unrelated to the F04 demo below. */
  result: SafeSpend | null;
  balanceVnd: number;
  session: Session | null;
  profile: Profile | null;
  token: string | null;
  plans: PlansListResponse | null;
  /** F06.3/F06.4: refetch GET /profile + GET /plans after a plan commits
   * or a stale conflict is discovered — same refetch `useSession` already
   * exposes for the profile-draft flow (F03.4). */
  refetch: () => void;
  /** F06.3: drop any UI tied to the old plan list once a receipt lands. */
  onPlanCommitted: (receipt: Receipt) => void;
}

/**
 * Container for server-derived results. The `result`/`balanceVnd` card above
 * is F02's existing chat-suggestion flow (unchanged). `LiveWorkspaceDemo`
 * below is F04's own addition: the closed component registry
 * (`registry.tsx`, ui.cashflow/ui.comparison/ui.draft/plan.committed/
 * tool.failed) plus the financial-summary card, cashflow chart+table, and
 * (F04.4) the cash/installment/defer/optimizer comparison table, driven by
 * a temporary human-usable trigger since the real voice/text event stream
 * (F05) doesn't exist yet. `useLiveWorkspaceDemo` is owned here (not inside
 * `LiveWorkspaceDemo` itself) so `PlanDraftFlow` (F06) can read the same
 * `scenarios` list — "lưu phương án này" always saves a real scenario_id one
 * of the F04 demo buttons already created, never a client-invented one.
 */
export default function WorkspaceArea({
  result,
  balanceVnd,
  session,
  profile,
  token,
  plans,
  refetch,
  onPlanCommitted,
}: WorkspaceAreaProps) {
  const demo = useLiveWorkspaceDemo(session, profile, token);
  return (
    <section className="workspace" aria-label="Không gian làm việc">
      {result && (
        <>
          <SummaryCard result={result} balanceVnd={balanceVnd} />
          <ActionPanel snapshotId={result.snapshot_id} />
        </>
      )}
      {session && profile && token && <LiveWorkspaceDemo demo={demo} />}
      <PlanDraftFlow
        token={token}
        profile={profile}
        plans={plans}
        scenarios={demo.scenarios}
        onCommitted={onPlanCommitted}
        refetch={refetch}
      />
    </section>
  );
}
