import type { PlansListResponse, Profile, UiEventEnvelope } from "../../api";
import type { PlanDraftState } from "../../state/plan";
import PlanDraftFlow from "../PlanDraftFlow";
import { renderUiComponentEvent } from "./registry";

interface WorkspaceAreaProps {
  /** Cards from the conversation, already accepted for this session/turn/snapshot. */
  cards: UiEventEnvelope[];
  profile: Profile | null;
  plans: PlansListResponse | null;
  draft: PlanDraftState;
}

/**
 * Server-derived results of the conversation, rendered only through the closed registry
 * (ui.cashflow / ui.comparison / tool.failed), plus the pending plan draft the assistant
 * prepared (confirm tap required) and the plan history.
 */
export default function WorkspaceArea({ cards, profile, plans, draft }: WorkspaceAreaProps) {
  return (
    <section className="workspace" aria-label="Không gian làm việc">
      {cards.map((card) => renderUiComponentEvent({ type: card.type, payload: card.payload, key: card.tool_call_id }).rendered)}
      <PlanDraftFlow profile={profile} plans={plans} draft={draft} />
    </section>
  );
}
