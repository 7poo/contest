import { useCallback, useEffect, useRef, useState } from "react";
import type { PlanDraftResponse, PlansListResponse, Profile, Receipt } from "../api";
import { usePlanDraft } from "../state/plan";
import type { SavableScenario } from "./workspace/useLiveWorkspaceDemo";
import PlanDraftCard from "./PlanDraftCard";
import PlanHistory from "./PlanHistory";

interface PlanDraftFlowProps {
  token: string | null;
  sessionId: string | null;
  profile: Profile | null;
  plans: PlansListResponse | null;
  /** An accepted ui.draft event, if the active assistant turn created one. */
  agentDraft?: PlanDraftResponse | null;
  /** Real scenario IDs returned by an agent tool call, never client-invented. */
  scenarios: SavableScenario[];
  onCommitted: (receipt: Receipt) => void;
  refetch: () => void;
}

/**
 * Plan drafts are built from a server-created scenario, previewed, and
 * explicitly confirmed in the UI. The natural-language agent trigger is
 * still pending; manual F04 test controls are not part of this screen.
 */
export default function PlanDraftFlow({
  token,
  sessionId,
  profile,
  plans,
  scenarios,
  agentDraft = null,
  onCommitted,
  refetch,
}: PlanDraftFlowProps) {
  const [receiptState, setReceiptState] = useState<{
    receipt: Receipt;
    sessionId: string | null;
    snapshotId: string | null;
  } | null>(null);
  const handleCommitted = useCallback(
    (value: Receipt) => {
      setReceiptState({ receipt: value, sessionId, snapshotId: profile?.snapshot_id ?? null });
      onCommitted(value);
    },
    [onCommitted, profile?.snapshot_id, sessionId],
  );
  const draft = usePlanDraft(token, profile, { onCommitted: handleCommitted, refetch }, sessionId);
  const receipt =
    receiptState?.sessionId === sessionId && receiptState.snapshotId === profile?.snapshot_id
      ? receiptState.receipt
      : null;
  const seenAgentDraftId = useRef<string | null>(null);

  useEffect(() => {
    if (!agentDraft) {
      seenAgentDraftId.current = null;
      return;
    }
    if (seenAgentDraftId.current === agentDraft.draft_id) return;
    seenAgentDraftId.current = agentDraft.draft_id;
    draft.adoptServerDraft(agentDraft);
  }, [agentDraft, draft.adoptServerDraft]);

  if (!token || !profile) return null;
  if (
    !draft.pendingDraft &&
    !agentDraft &&
    scenarios.length === 0 &&
    (plans?.plans.length ?? 0) === 0 &&
    !draft.error &&
    !receipt
  ) {
    return null;
  }

  return (
    <section className="panel plan-draft-flow" aria-label="Lưu và xác nhận kế hoạch">
      <div className="panel-head">
        <h3>Kế hoạch</h3>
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
          ) : null}
          {draft.error && (
            <p role="alert" className="error">
              {draft.error}
            </p>
          )}
        </>
      )}

      {receipt && (
        <div
          className="panel workspace-card plan-receipt"
          role="status"
          aria-live="polite"
          aria-labelledby="plan-receipt-title"
        >
          <div className="panel-head">
            <h3 id="plan-receipt-title">Kế hoạch đã được lưu</h3>
          </div>
          <p>Xác nhận thành công · {formatReceiptTime(receipt.committed_at)}</p>
        </div>
      )}

      <div className="panel-head">
        <h4>Kế hoạch đã lưu</h4>
      </div>
      <PlanHistory
        plans={plans?.plans ?? []}
        restoreDisabled={draft.pendingDraft !== null || draft.creating}
        onRestore={(planId) => void draft.createFromPlan(planId)}
      />
    </section>
  );
}

function formatReceiptTime(value: string): string {
  const committedAt = new Date(value);
  if (Number.isNaN(committedAt.getTime())) return value;
  return new Intl.DateTimeFormat("vi-VN", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "Asia/Ho_Chi_Minh",
  }).format(committedAt);
}
