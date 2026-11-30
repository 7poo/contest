import type { PlansListResponse, Profile } from "../api";
import type { PlanDraftState } from "../state/plan";
import PlanDraftCard from "./PlanDraftCard";
import PlanHistory from "./PlanHistory";

interface PlanDraftFlowProps {
  profile: Profile | null;
  plans: PlansListResponse | null;
  draft: PlanDraftState;
}

/**
 * The pending plan draft (created by the assistant when the user says "lưu phương án này")
 * and the plan history. Saving only ever happens here, on the user's confirm tap
 * (AGENTS.md: spoken confirmation is not enough).
 */
export default function PlanDraftFlow({ profile, plans, draft }: PlanDraftFlowProps) {
  if (!profile) return null;
  const history = plans?.plans ?? [];
  if (!draft.pendingDraft && history.length === 0 && !draft.error) return null;

  return (
    <section className="panel plan-draft-flow" aria-label="Lưu và xác nhận kế hoạch">
      {draft.pendingDraft && (
        <PlanDraftCard
          draft={draft.pendingDraft}
          profile={profile}
          busy={draft.confirming}
          error={draft.error}
          onCancel={draft.cancelDraft}
          onConfirm={() => void draft.confirmDraft()}
        />
      )}
      {!draft.pendingDraft && draft.error && (
        <p role="alert" className="error">
          {draft.error}
        </p>
      )}
      {history.length > 0 && (
        <>
          <div className="panel-head">
            <h4>Lịch sử kế hoạch</h4>
          </div>
          <PlanHistory
            plans={history}
            restoreDisabled={draft.pendingDraft !== null || draft.creating}
            onRestore={(planId) => void draft.createFromPlan(planId)}
          />
        </>
      )}
    </section>
  );
}
