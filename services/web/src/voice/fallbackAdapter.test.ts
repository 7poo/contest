import { afterEach, describe, expect, it, vi } from "vitest";
import { TextFallbackAdapter } from "./fallbackAdapter";
import {
  acceptAgentTurnResponse,
  beginEventTurn,
  createEventReducerState,
} from "../state/eventReducer";

afterEach(() => {
  vi.unstubAllGlobals();
});

const AGENT_TURN_BODY = (overrides: Record<string, unknown> = {}) => ({
  schema_version: 1,
  session_id: "session-a",
  turn_id: 1,
  snapshot_id: "snapshot-a",
  assistant_text: "Mức chi an toàn của bạn là 5.000.000 VND.",
  events: [],
  ...overrides,
});

function stubFetch(responses: Array<Record<string, unknown>>) {
  const fetchMock = vi.fn();
  for (const body of responses) fetchMock.mockResolvedValueOnce({ ok: true, json: async () => body });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("TextFallbackAdapter (F07 fallback path — no real provider involved)", () => {
  it("routes a user turn through POST /agent/turns with the connected session's bearer and snapshot", async () => {
    const fetchMock = stubFetch([AGENT_TURN_BODY()]);
    const adapter = new TextFallbackAdapter();
    await adapter.connect({ sessionId: "session-a", snapshotId: "snapshot-a", token: "secret-token" });

    const result = await adapter.sendUserTurn({ text: "Mức chi an toàn 30 ngày tới?" });

    expect(result.assistant_text).toBe(AGENT_TURN_BODY().assistant_text);
    expect(result.events).toEqual([]);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toContain("/agent/turns");
    expect(init.headers).toMatchObject({ Authorization: "Bearer secret-token" });
    const body = JSON.parse(init.body as string);
    expect(body).toMatchObject({
      input_text: "Mức chi an toàn 30 ngày tới?",
      snapshot_id: "snapshot-a",
    });
    expect(body.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
  });

  it("emits turn.started/transcript.final/tool.completed lifecycle events, never a fabricated transcript", async () => {
    stubFetch([AGENT_TURN_BODY()]);
    const adapter = new TextFallbackAdapter();
    await adapter.connect({ sessionId: "session-a", snapshotId: "snapshot-a", token: "t" });
    const seen: string[] = [];
    adapter.subscribe((event) => seen.push(event.type));

    await adapter.sendUserTurn({ text: "hỏi gì đó" });

    expect(seen).toEqual(["turn.started", "transcript.final", "tool.completed"]);
  });

  it("refuses to send before connect(), rather than silently no-op", async () => {
    const adapter = new TextFallbackAdapter();
    await expect(adapter.sendUserTurn({ text: "x" })).rejects.toThrow();
  });

  it("feeds its result through the exact same eventReducer stale-turn rules text input already uses", async () => {
    // Two turns race, like a user re-asking before the first reply lands.
    // The adapter itself does not decide which one wins — state/chat.ts's
    // reducer functions do, exactly as for typed text today.
    const fetchMock = vi.fn();
    const firstBody = AGENT_TURN_BODY({ turn_id: 1, assistant_text: "Trả lời cho câu hỏi đầu." });
    const secondBody = AGENT_TURN_BODY({ turn_id: 2, assistant_text: "Trả lời cho câu hỏi sau." });
    // First request resolves late (after the second one started).
    let resolveFirst!: (value: unknown) => void;
    fetchMock
      .mockImplementationOnce(
        () => new Promise((resolve) => (resolveFirst = () => resolve({ ok: true, json: async () => firstBody }))),
      )
      .mockResolvedValueOnce({ ok: true, json: async () => secondBody });
    vi.stubGlobal("fetch", fetchMock);

    const adapter = new TextFallbackAdapter();
    await adapter.connect({ sessionId: "session-a", snapshotId: "snapshot-a", token: "t" });

    let reducerState = createEventReducerState("session-a", "snapshot-a");
    const firstTurn = beginEventTurn(reducerState, "session-a", "snapshot-a");
    reducerState = firstTurn.state;
    const firstPromise = adapter.sendUserTurn({ text: "câu hỏi đầu" });

    const secondTurn = beginEventTurn(reducerState, "session-a", "snapshot-a");
    reducerState = secondTurn.state;
    const secondResult = await adapter.sendUserTurn({ text: "câu hỏi sau" });
    const secondAccepted = acceptAgentTurnResponse(reducerState, secondTurn.requestId, secondResult);
    expect(secondAccepted.accepted).toBe(true);
    reducerState = secondAccepted.state;

    resolveFirst(undefined);
    const firstResult = await firstPromise;
    const firstAccepted = acceptAgentTurnResponse(reducerState, firstTurn.requestId, firstResult);

    expect(firstAccepted.accepted).toBe(false);
    expect(reducerState.active_turn_id).toBe(2);
  });
});
