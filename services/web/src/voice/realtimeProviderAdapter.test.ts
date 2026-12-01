// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AgentTurnResponse, RealtimeSessionResponse } from "../api";
import { RealtimeProviderAdapter } from "./realtimeProviderAdapter";

const previousMediaDevices = Object.getOwnPropertyDescriptor(navigator, "mediaDevices");

afterEach(() => {
  vi.unstubAllGlobals();
  if (previousMediaDevices) Object.defineProperty(navigator, "mediaDevices", previousMediaDevices);
  else Reflect.deleteProperty(navigator, "mediaDevices");
});

class FakeTrack {
  enabled = true;
  stop = vi.fn();
}

class FakeStream {
  constructor(readonly track: FakeTrack) {}
  getAudioTracks() {
    return [this.track];
  }
  getTracks() {
    return [this.track];
  }
}

class FakeChannel extends EventTarget {
  readyState: RTCDataChannelState = "connecting";
  sent: string[] = [];

  send(message: string) {
    this.sent.push(message);
  }

  open() {
    this.readyState = "open";
    this.dispatchEvent(new Event("open"));
  }

  close() {
    this.readyState = "closed";
    this.dispatchEvent(new Event("close"));
  }

  receive(event: Record<string, unknown>) {
    this.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(event) }));
  }
}

class FakePeer extends EventTarget {
  connectionState: RTCPeerConnectionState = "new";
  localDescription: RTCSessionDescriptionInit | null = null;
  channel: FakeChannel | null = null;
  close = vi.fn(() => {
    this.connectionState = "closed";
  });

  createDataChannel() {
    this.channel = new FakeChannel();
    return this.channel as unknown as RTCDataChannel;
  }

  addTrack() {
    return {} as RTCRtpSender;
  }

  async createOffer(): Promise<RTCSessionDescriptionInit> {
    return { type: "offer", sdp: "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=ice-ufrag:test\r\n" };
  }

  async setLocalDescription(description: RTCSessionDescriptionInit) {
    this.localDescription = description;
  }

  async setRemoteDescription() {
    this.connectionState = "connected";
    this.channel?.open();
  }
}

const agentResponse: AgentTurnResponse = {
  schema_version: 1,
  session_id: "session-a",
  turn_id: 4,
  snapshot_id: "snapshot-a",
  assistant_text: "Đã nhận câu hỏi.",
  events: [],
};

function makeHarness(createRealtimeSession?: () => Promise<RealtimeSessionResponse>) {
  const track = new FakeTrack();
  const stream = new FakeStream(track) as unknown as MediaStream;
  const peer = new FakePeer();
  const postAgentTurn = vi.fn().mockResolvedValue(agentResponse);
  const closeRealtimeSession = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: vi.fn().mockResolvedValue(stream) },
  });
  vi.stubGlobal("RTCPeerConnection", FakePeer);

  const adapter = new RealtimeProviderAdapter({
    getUserMedia: async () => stream,
    createPeerConnection: () => peer as unknown as RTCPeerConnection,
    createRealtimeSession:
      createRealtimeSession ??
      (async () => ({ sdp_answer: "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n", realtime_session_id: "internal-session" })),
    postAgentTurn,
    closeRealtimeSession,
  });
  return { adapter, peer, channel: () => peer.channel, track, postAgentTurn, closeRealtimeSession };
}

const context = {
  sessionId: "session-a",
  snapshotId: "snapshot-a",
  token: "session-token",
  workflowId: "workflow-a",
  workflowRevision: 2,
};

describe("RealtimeProviderAdapter", () => {
  it("submits only the final transcript whose item id matches the manual commit", async () => {
    const harness = makeHarness();
    await harness.adapter.connect(context);
    expect(harness.track.enabled).toBe(true);
    const transcriptEvents: string[] = [];
    harness.adapter.subscribe((event) => {
      if (event.type === "transcript.final" && event.text) transcriptEvents.push(event.text);
    });

    harness.channel()?.receive({
      type: "conversation.item.input_audio_transcription.completed",
      item_id: "before-commit",
      content_index: 0,
      transcript: "stale prior text",
    });
    const turn = harness.adapter.sendUserTurn({ text: "ignored", requestId: "25f56ea1-3233-41ba-b730-c290aaed03e7" });
    expect(harness.channel()?.sent.map((message) => JSON.parse(message).type)).toContain("input_audio_buffer.commit");

    harness.channel()?.receive({
      type: "conversation.item.input_audio_transcription.completed",
      item_id: "other-item",
      content_index: 0,
      transcript: "wrong transcript",
    });
    harness.channel()?.receive({
      type: "conversation.item.input_audio_transcription.completed",
      item_id: "committed-item",
      content_index: 0,
      transcript: "Hỏi tổng chi tháng này.",
    });
    await Promise.resolve();
    expect(harness.postAgentTurn).not.toHaveBeenCalled();

    harness.channel()?.receive({ type: "input_audio_buffer.committed", item_id: "committed-item" });
    const result = await turn;

    expect(result).toBe(agentResponse);
    expect(transcriptEvents).toEqual(["Hỏi tổng chi tháng này."]);
    expect(harness.track.stop).toHaveBeenCalledOnce();
    expect(harness.postAgentTurn).toHaveBeenCalledWith(
      "session-token",
      {
        input_text: "Hỏi tổng chi tháng này.",
        snapshot_id: "snapshot-a",
        request_id: "25f56ea1-3233-41ba-b730-c290aaed03e7",
        workflow_id: "workflow-a",
        workflow_revision: 2,
      },
      undefined,
    );
    harness.adapter.disconnect();
  });

  it("closes a server-created session and releases the mic when abort races the handshake response", async () => {
    const controller = new AbortController();
    const harness = makeHarness(async () => {
      controller.abort();
      return {
        sdp_answer: "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n",
        realtime_session_id: "internal-session",
      };
    });
    const streams: Array<MediaStream | null> = [];

    await expect(
      harness.adapter.connect({ ...context, signal: controller.signal, onMicrophoneStream: (stream) => streams.push(stream) }),
    ).rejects.toMatchObject({ name: "AbortError" });

    expect(harness.track.stop).toHaveBeenCalledOnce();
    expect(harness.closeRealtimeSession).toHaveBeenCalledWith("session-token", "internal-session");
    expect(streams).toHaveLength(2);
    expect(streams[0]).not.toBeNull();
    expect(streams[1]).toBeNull();
    expect(harness.adapter.status).toBe("closed");
  });

  it("rejects a channel closed during negotiation and releases its resources", async () => {
    const harness = makeHarness();
    harness.peer.setRemoteDescription = async () => {
      window.setTimeout(() => harness.channel()?.close(), 0);
    };

    await expect(harness.adapter.connect(context)).rejects.toMatchObject({ name: "ProviderUnavailableError" });

    expect(harness.track.stop).toHaveBeenCalledOnce();
    expect(harness.adapter.status).toBe("closed");
  });
});
