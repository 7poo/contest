// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { useMicDemo } from "../voice/useMicDemo";
import { useAgentChat } from "./chat";
import { ApiError } from "../api/client";
import type { Profile, Session } from "../api";

const h = vi.hoisted(() => ({
  endpoint: null as null | { onSpeechStart: () => void; onUtterance: (data: ArrayBuffer) => void; onDetectionMode?: (mode: "loading" | "speech" | "manual") => void },
  capture: null as null | { signal: AbortSignal; onAudio: (data: Float32Array, rate: number) => void; onMicrophoneStream: (stream: MediaStream) => void },
  open: null as null | ((handle: { close: () => void }) => void),
  started: null as null | (() => void),
  finish: null as null | ((outcome: string) => void),
  push: vi.fn(), close: vi.fn(),
}));
vi.mock("../voice/micCapture", () => ({
  openMicCapture: vi.fn((options) => {
    h.capture = options;
    return new Promise((resolve) => { h.open = resolve; });
  }),
  VoiceEndpoint: class {
    constructor(options: NonNullable<typeof h.endpoint>) { h.endpoint = options; }
    reset() {}
    discard() {}
    push = h.push;
    finish() { return true; }
    enableSilero() { h.endpoint?.onDetectionMode?.("speech"); return Promise.resolve(true); }
  },
}));
vi.mock("../voice/voiceInput", () => ({ transcribeVoice: vi.fn().mockResolvedValue("Câu hỏi từ mic") }));
vi.mock("../voice/streamingSpeechPlayer", () => ({
  StreamingSpeechPlayer: class {
    unlock() { return Promise.resolve(); }
    stop() { h.finish?.("stopped"); }
    dispose() { this.stop(); }
    play(_token: string, _turn: unknown, started: () => void) {
      h.started = started;
      return new Promise((resolve) => { h.finish = resolve; });
    }
  },
}));
const profile: Profile = { snapshot_id: "snap", version: 1, as_of: "2026-11-28", balance_vnd: 1, reserve_vnd: 0, items: [], goals: [] };
const session: Session = { session_id: "session", snapshot_id: "snap", version: 1, token: "test" };

beforeEach(() => {
  vi.stubEnv("VITE_FINTWIN_LOCAL_VOICE_ENABLED", "1");
  vi.stubEnv("VITE_FINTWIN_DUPLEX_VOICE_ENABLED", "1");
  h.endpoint = null; h.capture = null; h.open = null; h.started = null; h.finish = null;
  h.close.mockClear(); h.push.mockClear();
  vi.spyOn(api, "listConversations").mockResolvedValue({ conversations: [] });
  vi.spyOn(api, "createConversation").mockResolvedValue({ id: "chat" });
  vi.spyOn(api, "postConversationTurn").mockResolvedValue({
    schema_version: 1, session_id: "session", snapshot_id: "snap", turn_id: 1,
    assistant_text: "Câu trả lời", events: [], workflow: null, workflow_id: null, workflow_revision: null,
  });
});
afterEach(() => { cleanup(); sessionStorage.clear(); vi.restoreAllMocks(); vi.unstubAllEnvs(); });
function mount() {
  return renderHook(() => {
    const voice = useMicDemo();
    return { ...useAgentChat(profile, session, voice), voice };
  });
}

it("opens before listening, mutes actual tracks, drops muted audio and releases capture on end", async () => {
  const { result } = mount();
  act(() => result.current.toggleCall());
  expect(result.current.callConnecting).toBe(true);
  const track = { enabled: true };
  await act(async () => {
    h.capture!.onMicrophoneStream({ getAudioTracks: () => [track] } as unknown as MediaStream);
    h.open!({ close: h.close });
  });
  expect(result.current.callConnecting).toBe(false);
  expect(result.current.callAutomatic).toBe(true);
  expect(result.current.voice.voiceState).toBe("listening");
  act(() => result.current.toggleCallMic());
  expect(track.enabled).toBe(false);
  expect(result.current.callMuted).toBe(true);
  expect(result.current.callAutomatic).toBe(true);
  act(() => h.capture!.onAudio(new Float32Array([.2]), 16000));
  expect(h.push).not.toHaveBeenCalled();
  act(() => result.current.toggleCallMic());
  expect(track.enabled).toBe(true);
  act(() => h.capture!.onAudio(new Float32Array([.2]), 16000));
  expect(h.push).toHaveBeenCalledOnce();
  act(() => result.current.endCall());
  expect(result.current.callActive).toBe(false);
  expect(h.close).toHaveBeenCalledOnce();
  expect(h.capture!.signal.aborted).toBe(true);
});

it("keeps processing until audio starts, then speaking until playback ends, and saves to the conversation", async () => {
  const { result } = mount();
  act(() => result.current.toggleCall());
  await act(async () => h.open!({ close: h.close }));
  act(() => h.endpoint!.onUtterance(new ArrayBuffer(4)));
  await waitFor(() => expect(h.started).not.toBeNull());
  expect(result.current.voice.voiceState).toBe("processing");
  expect(result.current.busy).toBe(true);
  expect(api.postConversationTurn).toHaveBeenCalledWith("test", "chat", expect.objectContaining({ input_text: "Câu hỏi từ mic", snapshot_id: "snap" }), expect.any(AbortSignal));
  act(() => h.started!());
  expect(result.current.voice.voiceState).toBe("speaking");
  expect(result.current.busy).toBe(true);
  await act(async () => h.finish!("completed"));
  expect(result.current.voice.voiceState).toBe("listening");
  expect(result.current.busy).toBe(false);
  expect(result.current.messages.map((item) => item.text)).toEqual(["Câu hỏi từ mic", "Câu trả lời"]);
});

it("allows cancelling permission opening and closes a capture that resolves late", async () => {
  const { result } = mount();
  act(() => result.current.toggleCall());
  act(() => result.current.endCall());
  expect(result.current.callConnecting).toBe(false);
  await act(async () => h.open!({ close: h.close }));
  expect(result.current.callActive).toBe(false);
  expect(h.close).toHaveBeenCalledOnce();
});

it("returns to listening after a failed answer and surfaces the error beside call controls", async () => {
  vi.mocked(api.postConversationTurn).mockRejectedValue(new ApiError(502, "server_error", "server error"));
  const { result } = mount();
  act(() => result.current.toggleCall());
  await act(async () => h.open!({ close: h.close }));
  act(() => h.endpoint!.onUtterance(new ArrayBuffer(4)));
  await waitFor(() => expect(result.current.voiceFallbackNotice).toContain("Trợ lý đang gặp sự cố"));
  expect(result.current.callActive).toBe(true);
  expect(result.current.voice.voiceState).toBe("listening");
  expect(result.current.busy).toBe(false);
});

it("speaking again stops playback and ending a live playback releases the mic", async () => {
  const { result } = mount();
  act(() => result.current.toggleCall());
  await act(async () => h.open!({ close: h.close }));
  act(() => h.endpoint!.onUtterance(new ArrayBuffer(4)));
  await waitFor(() => expect(h.started).not.toBeNull());
  act(() => h.started!());
  expect(result.current.voice.voiceState).toBe("speaking");
  await act(async () => h.endpoint!.onSpeechStart());
  expect(result.current.voice.voiceState).toBe("listening");
  act(() => result.current.endCall());
  expect(h.close).toHaveBeenCalledOnce();
  expect(result.current.callActive).toBe(false);
});

it("shows manual sending when speech detection fails instead of claiming auto-send is active", async () => {
  const { result } = mount();
  act(() => result.current.toggleCall());
  await act(async () => h.open!({ close: h.close }));
  act(() => h.endpoint!.onDetectionMode!("manual"));
  expect(result.current.callActive).toBe(true);
  expect(result.current.callAutomatic).toBe(false);
  expect(result.current.voiceFallbackNotice).toContain("tự gửi đang tắt");
});
