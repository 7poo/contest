import type { PlansListResponse, Profile, Receipt, UiEventEnvelope } from "../../api";
import PlanDraftFlow from "../PlanDraftFlow";
import { isPlanDraftPayload } from "../../state/eventReducer";
import { renderUiComponentEvent } from "./registry";
import BillSplitFlow from "../BillSplitFlow";
import ReconciliationFlow from "../ReconciliationFlow";
import type { Session } from "../../api";
import MonthlyMetricPanel from "./MonthlyMetricPanel";

export type ChatTool = "bill" | "reconcile" | "trends";

interface WorkspaceAreaProps {
  mode: "results" | "tools";
  /** Events already accepted by the session/turn/snapshot reducer. */
  events: UiEventEnvelope[];
  sessionId: string | null;
  session: Session | null;
  profile: Profile | null;
  token: string | null;
  plans: PlansListResponse | null;
  refetch: () => void;
  onPlanCommitted: (receipt: Receipt) => void;
  selectedTool?: ChatTool | null;
  onStartBillDemo?: () => void;
}

/** Closed registry rendering for accepted server events and current-workflow previews. */
export default function WorkspaceArea({ mode, events, sessionId, session, profile, token, plans, refetch, onPlanCommitted, selectedTool = null, onStartBillDemo }: WorkspaceAreaProps) {
  const draftEvent = events.find((event) => event.type === "ui.draft");
  const agentDraft = draftEvent && isPlanDraftPayload(draftEvent.payload) ? draftEvent.payload : null;
  const renderableEvents = events.filter((event) => event.type !== "ui.draft");

  return (
    <section className="workspace" aria-label={mode === "results" ? "Kết quả tài chính" : "Công cụ tài chính"}>
      {mode === "results" && renderableEvents.map((event, index) => {
        const rendered = renderUiComponentEvent({
          type: event.type,
          payload: event.payload,
          key: `${event.turn_id}:${event.tool_call_id}:${index}`,
        });
        return rendered.accepted ? rendered.rendered : null;
      })}
      {mode === "tools" && <><div hidden={selectedTool !== null}><PlanDraftFlow
        token={token}
        sessionId={sessionId}
        profile={profile}
        plans={plans}
        scenarios={[]}
        agentDraft={agentDraft}
        onCommitted={onPlanCommitted}
        refetch={refetch}
      /></div>
      <div data-tool-output="bill" hidden={selectedTool !== "bill"}>
        {session?.ledger_variant === "expanded" ? <BillSplitFlow token={token} session={session} profile={profile} refetch={refetch} /> : (
          <section className="panel workspace-card" aria-label="Chia hóa đơn">
            <h3>Chia hóa đơn bằng ảnh</h3>
            <p>Chức năng này cần phiên demo chia hóa đơn có các khoản chi mẫu. Tạo phiên mới sẽ chuyển khỏi cuộc trò chuyện hiện tại.</p>
            <button type="button" onClick={onStartBillDemo}>Tạo phiên demo chia hóa đơn</button>
          </section>
        )}
      </div>
      <div data-tool-output="reconcile" hidden={selectedTool !== "reconcile"}><ReconciliationFlow token={token} session={session} profile={profile} refetch={refetch} initiallyOpen /></div>
      <div data-tool-output="trends" hidden={selectedTool !== "trends"}><MonthlyMetricPanel token={token} session={session} profile={profile} refetch={refetch} initiallyOpen /></div></>}
    </section>
  );
}
