import { describe, expect, it } from "vitest";
import type { UiEventEnvelope } from "../api/types";
import { acceptEvent } from "./events";

const ctx = { sessionId: "s1", activeTurn: 4, snapshotId: "snap1" };
const event: UiEventEnvelope = {
  schema_version: 1,
  session_id: "s1",
  turn_id: 4,
  tool_call_id: "t",
  snapshot_id: "snap1",
  type: "ui.cashflow",
  payload: {},
};

describe("acceptEvent", () => {
  it("accepts an event for this session, turn and snapshot", () => {
    expect(acceptEvent(event, ctx)).toBe(true);
  });

  it.each([
    ["an older turn (late result after the user moved on)", { turn_id: 3 }],
    ["another session", { session_id: "s2" }],
    ["an old snapshot (profile changed since)", { snapshot_id: "snap0" }],
    ["a type outside the allowlist", { type: "ui.html" }],
    ["another schema version", { schema_version: 2 }],
  ])("rejects %s", (_label, change) => {
    expect(acceptEvent({ ...event, ...change } as UiEventEnvelope, ctx)).toBe(false);
  });
});
