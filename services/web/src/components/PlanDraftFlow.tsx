import type { PlansListResponse, Profile, Receipt } from "../api";
import { usePlanDraft } from "../state/plan";
import type { SavableScenario } from "./workspace/useLiveWorkspaceDemo";
import PlanDraftCard from "./PlanDraftCard";
import PlanHistory from "./PlanHistory";

interface PlanDraftFlowProps {
  token: string | null;
  profile: Profile | null;
  plans: PlansListResponse | null;
  /** Real scenario_ids already created this session via the F04 demo
   * triggers (`useLiveWorkspaceDemo.ts`) — "lưu phương án này" below always
   * saves one of these, never a fabricated id. */
  scenarios: SavableScenario[];
  onCommitted: (receipt: Receipt) => void;
  refetch: () => void;
}

/**
 * F06's entry point (mirrors `ProfileEditor.tsx`'s role for F03): the one
 * place a plan draft is created, previewed and confirmed, plus the plan
 * history a restore is picked from. A plan draft is always built from an
 * already-created `scenario_id` — "lưu phương án này" below is the UI action
 * the task describes ("user triggers a scenario via the F04 demo buttons,
 * then picks 'lưu phương án này'"), wired to the real
 * `POST /plans/drafts`/`POST /plans/{draft_id}/confirm`/
 * `POST /plans/{plan_id}/restore-drafts` routes — not just typed and unused.
 * There is still no voice/text trigger (F05/AI track) — this is the same
 * documented temporary human-usable stand-in F04's demo buttons already are.
 */
export default function PlanDraftFlow({ token, profile, plans, scenarios, onCommitted, refetch }: PlanDraftFlowProps) {
  const draft = usePlanDraft(token, profile, { onCommitted, refetch });

  if (!token || !profile) return null;

  return (
    <section className="panel plan-draft-flow" aria-label="Lưu và xác nhận kế hoạch">
      <div className="panel-head">
        <h3>Kế hoạch (F06)</h3>
      </div>

      {draft.pendingDraft ? (
        <PlanDraftCard
          draft={draft.pendingDraft}
          profile={profile}
          busy={draft.confirming}
          error={draft.error}
          onCancel={draft.cancelDraft}
          onConfirm={() => void draft.confirmDraft()}
        />
      ) : (
        <>
          {scenarios.length > 0 ? (
            <div>
              <p>Phương án đã mô phỏng có thể lưu thành kế hoạch:</p>
              <ul className="plan-history-list">
                {scenarios.map((scenario) => (
                  <li key={scenario.scenarioId} className="plan-history-item">
                    <span>{scenario.label}</span>
                    <button
                      type="button"
                      disabled={draft.creating}
                      aria-busy={draft.creating}
                      onClick={() => void draft.createFromScenario(scenario.scenarioId)}
                    >
                      Lưu phương án này
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <p>Chưa có phương án nào để lưu — hãy mô phỏng một phương án ở "Thử nghiệm trực tiếp (F04)" trước.</p>
          )}
          {draft.error && (
            <p role="alert" className="error">
              {draft.error}
            </p>
          )}
        </>
      )}

      <div className="panel-head">
        <h4>Lịch sử kế hoạch</h4>
      </div>
      <PlanHistory
        plans={plans?.plans ?? []}
        restoreDisabled={draft.pendingDraft !== null || draft.creating}
        onRestore={(planId) => void draft.createFromPlan(planId)}
      />
    </section>
  );
}
