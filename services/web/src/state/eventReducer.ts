import type { AgentTurnResponse, PlanDraftResponse, UiEventEnvelope } from "../api";
import {
  isCashflowEventPayload,
  isCompareOptionsEventPayload,
  isOptimizationOptionResult,
  isPurchaseOptionResult,
  isToolFailedPayload,
} from "../components/workspace/payloads";

/** Mirrors services/api/fintwin/events.py. Keep this list closed. */
export const UI_EVENT_TYPES = [
  "ui.cashflow",
  "ui.comparison",
  "ui.draft",
  "plan.committed",
  "tool.failed",
] as const;

export type UiEventType = (typeof UI_EVENT_TYPES)[number];

export interface EventReducerState {
  session_id: string | null;
  snapshot_id: string | null;
  /** Server-assigned turn ID for the currently accepted request. */
  active_turn_id: number | null;
  /** Client request generation used to discard responses that arrive late. */
  request_id: number;
  /** Accepted current-turn events plus a current-workflow comparison retained across read/clarification turns. */
  events: UiEventEnvelope[];
}

export interface AcceptedTurn {
  state: EventReducerState;
  accepted: boolean;
  assistant_text?: string;
}

export interface WorkflowComparisonCursor {
  workflow_id: string;
  workflow_revision: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isTurnId(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isIsoDate(value: unknown): value is string {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
}

function isAllowedType(value: unknown): value is UiEventType {
  return typeof value === "string" && (UI_EVENT_TYPES as readonly string[]).includes(value);
}

export function isPlanDraftPayload(value: unknown): value is PlanDraftResponse {
  if (!isRecord(value)) return false;
  const preview = value.preview;
  if (!isRecord(preview)) return false;
  const result = preview.result;
  const validPurchase =
    isRecord(result) &&
    result.snapshot_id === value.base_snapshot_id &&
    ["cash", "installment", "defer"].includes(String(result.payment_type)) &&
    isPurchaseOptionResult(result) &&
    Array.isArray(result.schedule) &&
    result.schedule.every(
      (payment) =>
        isRecord(payment) &&
        isIsoDate(payment.date) &&
        typeof payment.amount_vnd === "number" &&
        Number.isSafeInteger(payment.amount_vnd),
    ) &&
    Array.isArray(result.series) &&
    result.series.every(
      (point) =>
        isRecord(point) &&
        isIsoDate(point.date) &&
        typeof point.balance_vnd === "number" &&
        Number.isSafeInteger(point.balance_vnd) &&
        typeof point.reserve_gap_vnd === "number" &&
        Number.isSafeInteger(point.reserve_gap_vnd),
    );
  const validOptimization =
    isRecord(result) &&
    result.snapshot_id === value.base_snapshot_id &&
    isIsoDate(result.horizon_date) &&
    isOptimizationOptionResult(result);
  return (
    isNonEmptyString(value.draft_id) &&
    value.status === "pending" &&
    isNonEmptyString(value.base_snapshot_id) &&
    typeof value.base_version === "number" &&
    Number.isSafeInteger(value.base_version) &&
    value.base_version >= 1 &&
    isNonEmptyString(preview.scenario_id) &&
    isNonEmptyString(preview.scenario_kind) &&
    isRecord(preview.assumptions) &&
    (validPurchase || validOptimization) &&
    typeof preview.note === "string"
  );
}

function isCommittedPayload(value: unknown): boolean {
  if (!isRecord(value)) return false;
  return (
    isNonEmptyString(value.draft_id) &&
    value.status === "committed" &&
    isTurnId(value.version) &&
    isNonEmptyString(value.committed_at) &&
    isNonEmptyString(value.plan_id)
  );
}

function isPayloadValid(type: UiEventType, payload: unknown, envelopeSnapshotId: string): boolean {
  if (!isRecord(payload)) return false;
  switch (type) {
    case "ui.cashflow":
      return isCashflowEventPayload(payload) && payload.snapshot_id === envelopeSnapshotId;
    case "ui.comparison":
      return isCompareOptionsEventPayload(payload) && payload.snapshot_id === envelopeSnapshotId;
    case "ui.draft":
      return isPlanDraftPayload(payload) && payload.base_snapshot_id === envelopeSnapshotId;
    case "plan.committed":
      return isCommittedPayload(payload);
    case "tool.failed":
      return isToolFailedPayload(payload);
  }
}

function isUiEventEnvelope(value: unknown): value is UiEventEnvelope {
  if (!isRecord(value)) return false;
  if (!isAllowedType(value.type)) return false;
  return (
    value.schema_version === 1 &&
    isNonEmptyString(value.session_id) &&
    isTurnId(value.turn_id) &&
    isNonEmptyString(value.tool_call_id) &&
    isNonEmptyString(value.snapshot_id) &&
    isPayloadValid(value.type, value.payload, value.snapshot_id)
  );
}

export function createEventReducerState(sessionId: string | null, snapshotId: string | null): EventReducerState {
  return {
    session_id: sessionId,
    snapshot_id: snapshotId,
    active_turn_id: null,
    request_id: 0,
    events: [],
  };
}

/**
 * A new text turn invalidates prior turn events immediately, except for the
 * latest planning comparison when the active workflow cursor still matches.
 * `request_id` is local and only orders fetches; the backend remains the
 * source of `turn_id`.
 */
export function beginEventTurn(
  state: EventReducerState,
  sessionId: string,
  snapshotId: string,
  workflowCursor?: WorkflowComparisonCursor,
): { state: EventReducerState; requestId: number } {
  const requestId = state.request_id + 1;
  const retainedComparison =
    state.session_id === sessionId && state.snapshot_id === snapshotId && workflowCursor
      ? state.events
          .filter((event) => isPlanningComparisonForCursor(event, workflowCursor))
          .slice(-1)
      : [];
  const next = {
    session_id: sessionId,
    snapshot_id: snapshotId,
    active_turn_id: null,
    request_id: requestId,
    events: retainedComparison,
  } satisfies EventReducerState;
  return { state: next, requestId };
}

/**
 * Apply a candidate event only when its complete session/turn/snapshot
 * envelope matches the current state and both its type and payload validate.
 */
export function acceptUiEvent(state: EventReducerState, candidate: unknown): EventReducerState {
  if (state.active_turn_id === null || !isUiEventEnvelope(candidate)) return state;
  if (
    candidate.session_id !== state.session_id ||
    candidate.turn_id !== state.active_turn_id ||
    candidate.snapshot_id !== state.snapshot_id
  ) {
    return state;
  }
  if (state.events.some((event) => event.tool_call_id === candidate.tool_call_id && event.type === candidate.type)) {
    return state;
  }
  return { ...state, events: [...state.events, candidate] };
}

/**
 * Accept a server response only for the latest request generation. Invalid
 * response envelopes are rejected as a whole; individual stale or malformed
 * events are dropped by `acceptUiEvent` while valid assistant text can still
 * be shown for the current turn.
 */
export function acceptAgentTurnResponse(state: EventReducerState, requestId: number, candidate: unknown): AcceptedTurn {
  if (requestId !== state.request_id || !isRecord(candidate)) return { state, accepted: false };
  const response = candidate as Partial<AgentTurnResponse>;
  if (
    response.schema_version !== 1 ||
    response.session_id !== state.session_id ||
    !isTurnId(response.turn_id) ||
    response.snapshot_id !== state.snapshot_id ||
    typeof response.assistant_text !== "string" ||
    response.assistant_text.trim().length === 0 ||
    response.assistant_text.length > 4000 ||
    !Array.isArray(response.events) ||
    response.events.length > 30
  ) {
    return { state, accepted: false };
  }

  const hasNoWorkflow =
    response.workflow_id == null && response.workflow_revision == null && response.workflow == null;
  const responseHasWorkflow = response.workflow_id != null || response.workflow_revision != null;
  const responseWorkflowCursor =
    typeof response.workflow_id === "string" &&
    typeof response.workflow_revision === "number" &&
    Number.isSafeInteger(response.workflow_revision) &&
    response.workflow_revision >= 0
      ? {
          workflow_id: response.workflow_id,
          workflow_revision: response.workflow_revision,
        }
      : null;
  const retainedComparison = state.events.find(
    (event) =>
      event.type === "ui.comparison" &&
      response.workflow?.status !== "completed" &&
      (hasNoWorkflow ||
        (responseHasWorkflow && responseWorkflowCursor !== null &&
          isPlanningComparisonForCursor(event, responseWorkflowCursor))),
  );
  let next: EventReducerState = {
    ...state,
    active_turn_id: response.turn_id,
    events: retainedComparison ? [retainedComparison] : [],
  };
  for (const event of response.events) {
    if (!matchesResponseWorkflow(event, response)) continue;
    if (event.type === "ui.comparison") {
      const withoutPreviousComparison = {
        ...next,
        events: next.events.filter((existing) => existing.type !== "ui.comparison"),
      };
      const replacement = acceptUiEvent(withoutPreviousComparison, event);
      next = replacement === withoutPreviousComparison ? acceptUiEvent(next, event) : replacement;
    } else {
      next = acceptUiEvent(next, event);
    }
  }
  return { state: next, accepted: true, assistant_text: response.assistant_text };
}

function isPlanningComparisonForCursor(
  event: UiEventEnvelope,
  cursor: WorkflowComparisonCursor,
): boolean {
  if (event.type !== "ui.comparison" || !isRecord(event.payload)) return false;
  return (
    event.payload.workflow_id === cursor.workflow_id &&
    event.payload.workflow_revision === cursor.workflow_revision
  );
}

/** Planning comparison/draft events must belong to the workflow revision
 * echoed on their enclosing response. This keeps an old workflow preview out
 * of the workspace even if a malformed or raced response has a fresh turn
 * envelope. Legacy v0.6 events remain valid without workflow metadata. */
function matchesResponseWorkflow(event: unknown, response: Partial<AgentTurnResponse>): boolean {
  if (!isRecord(event) || (event.type !== "ui.comparison" && event.type !== "ui.draft")) return true;
  if (!isRecord(event.payload)) return true; // The normal payload validator drops malformed events next.
  const payload = event.payload;
  const responseHasWorkflow = response.workflow_id != null || response.workflow_revision != null;
  const eventHasWorkflow = payload.workflow_id !== undefined || payload.workflow_revision !== undefined;
  if (!responseHasWorkflow && !eventHasWorkflow) return true;
  return (
    responseHasWorkflow &&
    eventHasWorkflow &&
    payload.workflow_id === response.workflow_id &&
    payload.workflow_revision === response.workflow_revision
  );
}
