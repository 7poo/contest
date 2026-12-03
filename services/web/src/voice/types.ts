/**
 * Shared voice UI state. Two voice paths are planned (docs/architecture.md):
 * the realtime provider adapter (F07, WebRTC — not built yet) and the
 * server-side STT fallback that exists today (`useVoiceInput` →
 * POST /voice/transcribe). Neither path invents a transcript or a financial
 * result on the client.
 */
import type { VoiceTranscribeResponse } from "../api/types";

export type VoiceState = "idle" | "listening" | "processing" | "speaking";

export type MicPermissionState = "unknown" | "granted" | "denied" | "unavailable";

/** What chat state needs from any voice implementation. */
export interface VoiceController {
  voiceState: VoiceState;
  permission: MicPermissionState;
  muted: boolean;
  toggleMute: () => void;
  /** Idle or speaking: start listening (barge-in). Listening: stop and transcribe. */
  tapMic: () => Promise<void>;
  setProcessing: (value: boolean) => void;
  setSpeaking: (value: boolean) => void;
}

export interface VoiceTranscript extends VoiceTranscribeResponse {
  /** Increments per utterance so the input bar can react to each new one. */
  id: number;
}

export interface VoiceInputController extends VoiceController {
  lastTranscript: VoiceTranscript | null;
  /** Short Vietnamese message for the status line; never contains audio or bearer data. */
  error: string | null;
  /** Milliseconds recorded so far while listening (for the timer UI). */
  elapsedMs: number;
  /** Start listening if idle or speaking (hands-free follow-up after a spoken reply). */
  listen: () => Promise<void>;
}
