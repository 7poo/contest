import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "./client";
import { postAgentTurn } from "./realtime";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("replays a text turn with the same UUID and exact body after a network failure", async () => {
  const response = {
    schema_version: 1,
    session_id: "session-a",
    turn_id: 1,
    snapshot_id: "snapshot-a",
    assistant_text: "Đã nhận câu hỏi.",
    events: [],
  };
  const fetchMock = vi
    .fn()
    .mockRejectedValueOnce(new TypeError("network unavailable"))
    .mockResolvedValueOnce({ ok: true, status: 200, json: async () => response });
  vi.stubGlobal("fetch", fetchMock);

  const result = await postAgentTurn("session-token", {
    input_text: "Mức chi an toàn 30 ngày tới?",
    snapshot_id: "snapshot-a",
  });

  expect(result).toEqual(response);
  expect(fetchMock).toHaveBeenCalledTimes(2);
  const firstBody = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body));
  const replayBody = JSON.parse(String(fetchMock.mock.calls[1]?.[1]?.body));
  expect(firstBody).toMatchObject({
    input_text: "Mức chi an toàn 30 ngày tới?",
    snapshot_id: "snapshot-a",
  });
  expect(firstBody.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
  expect(replayBody).toEqual(firstBody);
});

it("does not retry a generic 409 conflict", async () => {
  const response = new Response(JSON.stringify({ detail: "workflow revision is stale" }), {
    status: 409,
    headers: { "Content-Type": "application/json" },
  });
  const fetchMock = vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", fetchMock);

  await expect(
    postAgentTurn("session-token", {
      input_text: "Tạo bản nháp phương án 1",
      snapshot_id: "snapshot-a",
      request_id: "25f56ea1-3233-41ba-b730-c290aaed03e7",
    }),
  ).rejects.toBeInstanceOf(ApiError);
  expect(fetchMock).toHaveBeenCalledTimes(1);
});
