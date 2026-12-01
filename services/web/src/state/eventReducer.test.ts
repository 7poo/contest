import { describe, expect, it } from "vitest";
import {
  acceptAgentTurnResponse,
  acceptUiEvent,
  beginEventTurn,
  createEventReducerState,
  type EventReducerState,
} from "./eventReducer";

const validCashflowEvent = (overrides: Record<string, unknown> = {}) => ({
  schema_version: 1,
  session_id: "session-a",
  turn_id: 1,
  tool_call_id: "tool-1",
  snapshot_id: "snapshot-a",
  type: "ui.cashflow",
  payload: {
    source: "financial_summary",
    snapshot_id: "snapshot-a",
    horizon_date: "2026-11-29",
    reserve_vnd: 15_000_000,
    series: [{ date: "2026-11-29", balance_vnd: 35_000_000, reserve_gap_vnd: 20_000_000 }],
    summary: {
      as_of: "2026-11-29",
      balance_vnd: 35_000_000,
      available_vnd: 20_000_000,
      shortfall_vnd: 0,
      minimum_balance_vnd: 35_000_000,
    },
  },
  ...overrides,
});

const validPlanningComparisonEvent = (workflowId: string, revision: number) => ({
  schema_version: 1,
  session_id: "session-a",
  turn_id: 1,
  tool_call_id: `comparison-${revision}`,
  snapshot_id: "snapshot-a",
  type: "ui.comparison",
  payload: {
    snapshot_id: "snapshot-a",
    horizon_date: "2027-10-01",
    assumptions_note: "Current planning comparison.",
    workflow_id: workflowId,
    workflow_revision: revision,
    options: [
      {
        scenario_id: "option-a",
        assumptions: { horizon_date: "2027-10-01", goal_ids: ["goal-a"] },
        created_at: "2026-11-29T00:00:00Z",
        result: {
          feasible: true,
          reason: null,
          reserve_vnd: 15_000_000,
          minimum_balance_vnd: 20_000_000,
          allocation: { "goal-a": 1_000_000 },
          unmet_goals: [],
        },
      },
      {
        scenario_id: "option-b",
        assumptions: { horizon_date: "2027-10-01", goal_ids: ["goal-a"] },
        created_at: "2026-11-29T00:00:00Z",
        result: {
          feasible: true,
          reason: null,
          reserve_vnd: 15_000_000,
          minimum_balance_vnd: 20_000_000,
          allocation: { "goal-a": 1_000_000 },
          unmet_goals: [],
        },
      },
    ],
  },
});

function activeState(): EventReducerState {
  const started = beginEventTurn(createEventReducerState("session-a", "snapshot-a"), "session-a", "snapshot-a");
  const result = acceptAgentTurnResponse(started.state, started.requestId, {
    schema_version: 1,
    session_id: "session-a",
    turn_id: 1,
    snapshot_id: "snapshot-a",
    assistant_text: "Đây là kết quả từ máy chủ.",
    events: [],
  });
  expect(result.accepted).toBe(true);
  return result.state;
}

function stateWithPlanningComparison(workflowRevision = 2): EventReducerState {
  return acceptUiEvent(activeState(), validPlanningComparisonEvent("workflow-a", workflowRevision));
}

describe("F05 event reducer", () => {
  it("accepts schema v1 allowlisted events with the active session, turn, snapshot, and typed payload", () => {
    const state = acceptUiEvent(activeState(), validCashflowEvent());
    expect(state.events).toHaveLength(1);
    expect(state.events[0]?.type).toBe("ui.cashflow");
  });

  it("rejects stale turns, foreign sessions, and snapshots that do not match the active context", () => {
    const active = activeState();
    const candidates = [
      validCashflowEvent({ turn_id: 0 }),
      validCashflowEvent({ session_id: "session-b" }),
      validCashflowEvent({ snapshot_id: "snapshot-b" }),
    ];
    for (const candidate of candidates) expect(acceptUiEvent(active, candidate)).toBe(active);
  });

  it("rejects unknown component types and malformed payloads without exposing them to a renderer", () => {
    const active = activeState();
    const unknownType = validCashflowEvent({ type: "ui.raw_html", payload: { html: "<img src=x onerror=alert(1)>" } });
    const malformedPayload = validCashflowEvent({ payload: ["not", "an", "object"] });
    const mismatchedPayloadSnapshot = validCashflowEvent({
      payload: { ...validCashflowEvent().payload, snapshot_id: "snapshot-b" },
    });
    expect(acceptUiEvent(active, unknownType)).toBe(active);
    expect(acceptUiEvent(active, malformedPayload)).toBe(active);
    expect(acceptUiEvent(active, mismatchedPayloadSnapshot)).toBe(active);
  });

  it("requires schema version 1 on each event envelope", () => {
    const active = activeState();
    expect(acceptUiEvent(active, validCashflowEvent({ schema_version: 2 }))).toBe(active);
  });

  it("rejects response envelopes from a wrong session or snapshot", () => {
    const started = beginEventTurn(createEventReducerState("session-a", "snapshot-a"), "session-a", "snapshot-a");
    const response = {
      schema_version: 1,
      session_id: "session-a",
      turn_id: 1,
      snapshot_id: "snapshot-a",
      assistant_text: "Trả lời.",
      events: [],
    };
    expect(acceptAgentTurnResponse(started.state, started.requestId, { ...response, session_id: "session-b" }).accepted).toBe(false);
    expect(acceptAgentTurnResponse(started.state, started.requestId, { ...response, snapshot_id: "snapshot-b" }).accepted).toBe(false);
  });

  it("drops a late response after a newer turn starts and only accepts the latest response", () => {
    const first = beginEventTurn(createEventReducerState("session-a", "snapshot-a"), "session-a", "snapshot-a");
    const second = beginEventTurn(first.state, "session-a", "snapshot-a");
    const late = acceptAgentTurnResponse(second.state, first.requestId, {
      schema_version: 1,
      session_id: "session-a",
      turn_id: 1,
      snapshot_id: "snapshot-a",
      assistant_text: "Câu trả lời cũ.",
      events: [validCashflowEvent()],
    });
    expect(late.accepted).toBe(false);
    expect(late.state).toBe(second.state);

    const current = acceptAgentTurnResponse(second.state, second.requestId, {
      schema_version: 1,
      session_id: "session-a",
      turn_id: 2,
      snapshot_id: "snapshot-a",
      assistant_text: "Câu trả lời mới.",
      events: [validCashflowEvent({ turn_id: 2, tool_call_id: "tool-2" })],
    });
    expect(current.accepted).toBe(true);
    expect(current.assistant_text).toBe("Câu trả lời mới.");
    expect(current.state.events.map((event) => event.tool_call_id)).toEqual(["tool-2"]);
  });

  it("drops a planning preview whose workflow revision differs from its response", () => {
    const started = beginEventTurn(createEventReducerState("session-a", "snapshot-a"), "session-a", "snapshot-a");
    const response = acceptAgentTurnResponse(started.state, started.requestId, {
      schema_version: 1,
      session_id: "session-a",
      turn_id: 1,
      snapshot_id: "snapshot-a",
      assistant_text: "Đây là so sánh mới.",
      workflow_id: "workflow-a",
      workflow_revision: 3,
      workflow: { snapshot_id: "snapshot-a" },
      events: [validPlanningComparisonEvent("workflow-a", 2)],
    });

    expect(response.accepted).toBe(true);
    expect(response.state.events).toEqual([]);
    expect(response.assistant_text).toBe("Đây là so sánh mới.");
  });

  it("keeps the current planning comparison through clarification and read-only turns in the same workflow", () => {
    const original = stateWithPlanningComparison();
    const comparison = original.events[0];
    expect(comparison?.type).toBe("ui.comparison");

    const sideRead = beginEventTurn(original, "session-a", "snapshot-a", {
      workflow_id: "workflow-a",
      workflow_revision: 2,
    });
    expect(sideRead.state.events).toEqual([comparison]);
    const readResponse = acceptAgentTurnResponse(sideRead.state, sideRead.requestId, {
      schema_version: 1,
      session_id: "session-a",
      turn_id: 2,
      snapshot_id: "snapshot-a",
      assistant_text: "Đây là kết quả tra cứu.",
      workflow_id: null,
      workflow_revision: null,
      workflow: null,
      events: [],
    });
    expect(readResponse.accepted).toBe(true);
    expect(readResponse.state.events).toEqual([comparison]);

    const clarification = beginEventTurn(readResponse.state, "session-a", "snapshot-a", {
      workflow_id: "workflow-a",
      workflow_revision: 2,
    });
    const clarificationResponse = acceptAgentTurnResponse(clarification.state, clarification.requestId, {
      schema_version: 1,
      session_id: "session-a",
      turn_id: 3,
      snapshot_id: "snapshot-a",
      assistant_text: "Bạn muốn ưu tiên mục tiêu nào?",
      workflow_id: "workflow-a",
      workflow_revision: 2,
      workflow: { status: "comparison_ready", snapshot_id: "snapshot-a", base_version: 1 },
      events: [],
    });
    expect(clarificationResponse.accepted).toBe(true);
    expect(clarificationResponse.state.events).toEqual([comparison]);
  });

  it("clears a retained comparison when its workflow cursor changes or is absent", () => {
    const original = stateWithPlanningComparison();
    const staleRevision = beginEventTurn(original, "session-a", "snapshot-a", {
      workflow_id: "workflow-a",
      workflow_revision: 3,
    });
    expect(staleRevision.state.events).toEqual([]);

    const noWorkflow = beginEventTurn(original, "session-a", "snapshot-a");
    expect(noWorkflow.state.events).toEqual([]);

    const started = beginEventTurn(original, "session-a", "snapshot-a", {
      workflow_id: "workflow-a",
      workflow_revision: 2,
    });
    const changedResponse = acceptAgentTurnResponse(started.state, started.requestId, {
      schema_version: 1,
      session_id: "session-a",
      turn_id: 2,
      snapshot_id: "snapshot-a",
      assistant_text: "Đã cập nhật phương án.",
      workflow_id: "workflow-a",
      workflow_revision: 3,
      workflow: { status: "comparison_ready", snapshot_id: "snapshot-a", base_version: 1 },
      events: [],
    });
    expect(changedResponse.state.events).toEqual([]);
  });

  it("replaces a retained comparison when the same workflow returns a newer comparison", () => {
    const original = stateWithPlanningComparison();
    const started = beginEventTurn(original, "session-a", "snapshot-a", {
      workflow_id: "workflow-a",
      workflow_revision: 2,
    });
    const replacement = validPlanningComparisonEvent("workflow-a", 2);
    replacement.turn_id = 2;
    replacement.tool_call_id = "comparison-latest";
    replacement.payload.assumptions_note = "Updated comparison.";
    const response = acceptAgentTurnResponse(started.state, started.requestId, {
      schema_version: 1,
      session_id: "session-a",
      turn_id: 2,
      snapshot_id: "snapshot-a",
      assistant_text: "Đây là so sánh mới.",
      workflow_id: "workflow-a",
      workflow_revision: 2,
      workflow: { status: "comparison_ready", snapshot_id: "snapshot-a", base_version: 1 },
      events: [replacement],
    });

    expect(response.state.events).toHaveLength(1);
    expect(response.state.events[0]?.tool_call_id).toBe("comparison-latest");
    expect(response.state.events[0]?.payload.assumptions_note).toBe("Updated comparison.");
  });
});
