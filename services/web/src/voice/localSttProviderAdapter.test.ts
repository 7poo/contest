import { expect, it, vi } from "vitest";
import { LocalSttProviderAdapter } from "./localSttProviderAdapter";
import { type openMicCapture, PCM_SAMPLE_RATE } from "./micCapture";
import { transcribeVoice } from "./voiceInput";

function makeAdapter() {
  const close = vi.fn();
  const captureMic = vi.fn<typeof openMicCapture>(async (options) => {
    options.onAudio(Float32Array.of(0.5, -0.5), PCM_SAMPLE_RATE);
    return { close };
  });
  const transcribeVoice = vi.fn<typeof import("./voiceInput").transcribeVoice>();
  const postAgentTurn = vi.fn();
  return { close, transcribeVoice, postAgentTurn, adapter: new LocalSttProviderAdapter({
    openMicCapture: captureMic, transcribeVoice, postAgentTurn,
  }) };
}

const context = {
  sessionId: "session", snapshotId: "snapshot", token: "token", workflowId: "workflow", workflowRevision: 0,
};

it("sends only the finalized transcript to the agent with its snapshot and workflow cursor", async () => {
  const { adapter, close, postAgentTurn, transcribeVoice } = makeAdapter();
  transcribeVoice.mockImplementation(async (_token, audio) => {
    expect(close).toHaveBeenCalled();
    expect(new DataView(audio).getInt16(0, true)).toBe(16384);
    return "Kế hoạch tài chính";
  });
  await adapter.connect(context);
  expect(postAgentTurn).not.toHaveBeenCalled();
  const onEvent = vi.fn();
  adapter.subscribe(onEvent);
  await adapter.sendUserTurn({ text: "ignored", requestId: "request" });
  expect(onEvent).toHaveBeenCalledWith({ type: "transcript.final", text: "Kế hoạch tài chính" });
  expect(postAgentTurn).toHaveBeenCalledWith("token", {
    input_text: "Kế hoạch tài chính", request_id: "request", snapshot_id: "snapshot",
    workflow_id: "workflow", workflow_revision: 0,
  }, expect.any(AbortSignal));
});

it("discards a transcript that resolves after the adapter has disconnected", async () => {
  const { adapter, postAgentTurn, transcribeVoice } = makeAdapter();
  let finish!: (text: string) => void;
  transcribeVoice.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  await adapter.connect(context);
  const onEvent = vi.fn();
  adapter.subscribe(onEvent);
  const result = adapter.sendUserTurn({ text: "", requestId: "request" });
  adapter.disconnect();
  finish("stale text");
  await expect(result).rejects.toMatchObject({ name: "AbortError" });
  expect(onEvent).not.toHaveBeenCalled();
  expect(postAgentTurn).not.toHaveBeenCalled();
});

it("uploads bounded binary PCM with the session bearer and validates the returned transcript", async () => {
  const pcm = new ArrayBuffer(20);
  const fetch = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({ transcript: "  Xin chào  " })))
    .mockResolvedValueOnce(new Response(JSON.stringify({ transcript: " " })));
  vi.stubGlobal("fetch", fetch);
  try {
    await expect(transcribeVoice("token", pcm)).resolves.toBe("Xin chào");
    expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/\/voice\/transcribe$/), expect.objectContaining({
      method: "POST",
      headers: { Authorization: "Bearer token", "Content-Type": "application/octet-stream" },
      body: pcm,
    }));
    await expect(transcribeVoice("token", pcm)).rejects.toMatchObject({ reason: "provider_disconnected" });
    await expect(transcribeVoice("token", new ArrayBuffer(960_002))).rejects.toMatchObject({ reason: "provider_disconnected" });
    expect(fetch).toHaveBeenCalledTimes(2);
  } finally {
    vi.unstubAllGlobals();
  }
});
