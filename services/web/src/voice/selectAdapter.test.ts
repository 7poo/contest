import { afterEach, describe, expect, it, vi } from "vitest";
import { selectVoiceAdapter } from "./selectAdapter";
import { TextFallbackAdapter } from "./fallbackAdapter";
import { ProviderUnavailableError, type VoiceProviderAdapter } from "./providerAdapter";

afterEach(() => {
  vi.unstubAllGlobals();
});

const CONTEXT = { sessionId: "session-a", snapshotId: "snapshot-a", token: "t" };

function stubAgentTurnFetch() {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        schema_version: 1,
        session_id: "session-a",
        turn_id: 1,
        snapshot_id: "snapshot-a",
        assistant_text: "ok",
        events: [],
      }),
    }),
  );
}

describe("selectVoiceAdapter (F07 explicit real-vs-fallback switch)", () => {
  it("falls back when mic permission is denied, without ever attempting a provider connect", async () => {
    const createRealtimeAdapter = vi.fn();
    stubAgentTurnFetch();
    const { adapter, fallbackReason } = await selectVoiceAdapter(
      { providerConfigured: true, micPermission: "denied" },
      CONTEXT,
      createRealtimeAdapter,
    );
    expect(fallbackReason).toBe("mic_permission_denied");
    expect(adapter).toBeInstanceOf(TextFallbackAdapter);
    expect(createRealtimeAdapter).not.toHaveBeenCalled();
  });

  it("falls back when the mic is unavailable on this device", async () => {
    stubAgentTurnFetch();
    const { adapter, fallbackReason } = await selectVoiceAdapter(
      { providerConfigured: true, micPermission: "unavailable" },
      CONTEXT,
    );
    expect(fallbackReason).toBe("mic_unavailable");
    expect(adapter.kind).toBe("text-fallback");
  });

  it("falls back when no provider is configured in this environment (the real condition today)", async () => {
    stubAgentTurnFetch();
    const { adapter, fallbackReason } = await selectVoiceAdapter(
      { providerConfigured: false, micPermission: "granted" },
      CONTEXT,
    );
    expect(fallbackReason).toBe("no_provider_configured");
    expect(adapter.kind).toBe("text-fallback");
  });

  it("falls back when a configured provider's connect() fails (e.g. WebRTC negotiation failure)", async () => {
    stubAgentTurnFetch();
    const failingAdapter: VoiceProviderAdapter = {
      kind: "realtime-provider",
      status: "idle",
      connect: vi.fn().mockRejectedValue(new ProviderUnavailableError("webrtc_connect_failed")),
      disconnect: vi.fn(),
      sendUserTurn: vi.fn(),
      subscribe: vi.fn(() => () => {}),
    };
    const { adapter, fallbackReason } = await selectVoiceAdapter(
      { providerConfigured: true, micPermission: "granted" },
      CONTEXT,
      () => failingAdapter,
    );
    expect(fallbackReason).toBe("webrtc_connect_failed");
    expect(adapter.kind).toBe("text-fallback");
    expect(failingAdapter.connect).toHaveBeenCalledTimes(1);
  });

  it("falls back on any other thrown error from connect(), defaulting to webrtc_connect_failed", async () => {
    stubAgentTurnFetch();
    const failingAdapter: VoiceProviderAdapter = {
      kind: "realtime-provider",
      status: "idle",
      connect: vi.fn().mockRejectedValue(new Error("boom")),
      disconnect: vi.fn(),
      sendUserTurn: vi.fn(),
      subscribe: vi.fn(() => () => {}),
    };
    const { fallbackReason } = await selectVoiceAdapter(
      { providerConfigured: true, micPermission: "granted" },
      CONTEXT,
      () => failingAdapter,
    );
    expect(fallbackReason).toBe("webrtc_connect_failed");
  });

  it("uses the real provider adapter when it is configured and connects successfully", async () => {
    const connectedAdapter: VoiceProviderAdapter = {
      kind: "realtime-provider",
      status: "idle",
      connect: vi.fn().mockResolvedValue(undefined),
      disconnect: vi.fn(),
      sendUserTurn: vi.fn(),
      subscribe: vi.fn(() => () => {}),
    };
    const { adapter, fallbackReason } = await selectVoiceAdapter(
      { providerConfigured: true, micPermission: "granted" },
      CONTEXT,
      () => connectedAdapter,
    );
    expect(fallbackReason).toBeNull();
    expect(adapter).toBe(connectedAdapter);
  });

  it("the default real-adapter factory (no real provider exists) always resolves to fallback", async () => {
    // This is the honest default: with nothing injected, there genuinely is
    // no provider credential in this environment, so selection must land on
    // text fallback every time, not throw and not silently hang.
    stubAgentTurnFetch();
    const { adapter, fallbackReason } = await selectVoiceAdapter(
      { providerConfigured: true, micPermission: "granted" },
      CONTEXT,
    );
    expect(fallbackReason).toBe("no_provider_configured");
    expect(adapter.kind).toBe("text-fallback");
  });
});
