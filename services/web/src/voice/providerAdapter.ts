import type { AgentTurnResponse } from "../api";

/**
 * Provider adapter boundary for authenticated, one-turn realtime voice and
 * the deterministic text fallback. Both paths return the existing
 * `/agent/turns` envelope so they share the same reducer and stale guards.
 *
 * Provider events are reduced to transcript/lifecycle hints only. The
 * provider never chooses a tool or UI component; structured results come
 * from `POST /agent/turns` and pass the existing event reducer allowlist.
 */

/** Why a voice turn could not proceed or switched to text. */
export type FallbackReason =
  | "no_provider_configured"
  | "mic_permission_denied"
  | "mic_unavailable"
  | "webrtc_connect_failed"
  | "provider_disconnected"
  | "no_speech_detected"
  | "explicit_user_choice";

export class ProviderUnavailableError extends Error {
  readonly reason: FallbackReason;
  constructor(reason: FallbackReason, message?: string) {
    super(message ?? `voice provider unavailable: ${reason}`);
    this.reason = reason;
    this.name = "ProviderUnavailableError";
  }
}

/** Context every adapter needs; mirrors what app session auth already gives the browser. */
export interface AdapterConnectContext {
  sessionId: string;
  snapshotId: string;
  token: string;
  /** Local fallback forwards the server-issued planning cursor with text turns. */
  workflowId?: string;
  workflowRevision?: number;
  signal?: AbortSignal;
  /** Optional local-only metering hook; raw audio remains in the browser. */
  onMicrophoneStream?: (stream: MediaStream | null) => void;
}

export interface VoiceUserTurnInput {
  /**
   * The text fallback sends this literal text. The realtime adapter ignores
   * it and uses one manually committed microphone turn.
   */
  text: string;
  /** Client UUID for this logical turn, reused by the API transport on retries. */
  requestId?: string;
}

/**
 * The result a turn produces. This is deliberately the *exact* same
 * envelope `state/eventReducer.ts`'s `acceptAgentTurnResponse` already
 * validates for text (`schema_version`, `session_id`, `turn_id`,
 * `snapshot_id`, `assistant_text`, `events`) — not a trimmed subset. A
 * voice adapter that only forwarded `{assistant_text, events}` would force
 * a second, parallel acceptance path instead of reusing the one that
 * already enforces "reject stale (session_id, turn_id, snapshot_id)".
 */
export type VoiceTurnResult = AgentTurnResponse;

export type NormalizedVoiceEventType =
  | "turn.started"
  | "turn.interrupted"
  | "tool.requested"
  | "tool.completed"
  | "transcript.partial"
  | "transcript.final";

export interface NormalizedVoiceEvent {
  type: NormalizedVoiceEventType;
  /** Present once a turn has a server-assigned turn id (text fallback gets this from the `/agent/turns` response). */
  turnId?: number;
  text?: string;
}

export type AdapterStatus = "idle" | "connecting" | "connected" | "unavailable" | "closed";

/**
 * Shape a provider adapter must implement. `connect` is expected to throw
 * `ProviderUnavailableError` (never resolve into a half-connected state) when
 * it cannot proceed — callers use that to decide whether to fall back.
 */
export interface VoiceProviderAdapter {
  readonly kind: "realtime-provider" | "local-stt-provider" | "text-fallback";
  readonly status: AdapterStatus;
  connect(context: AdapterConnectContext): Promise<void>;
  disconnect(): void;
  /**
   * Submit one user turn and resolve with the same validated shape
   * state/eventReducer.ts already expects from `POST /agent/turns`. A new
   * call before the previous one resolves must still let the caller apply
   * the existing stale-turn rules in state/eventReducer.ts — this method
   * does not do its own superseding; the caller (state/chat.ts style code)
   * is the single place that owns turn ordering, same as it does for text.
   */
  sendUserTurn(input: VoiceUserTurnInput, signal?: AbortSignal): Promise<VoiceTurnResult>;
  /** Lifecycle/transcript events for voice UI only (mic state, "listening" vs "speaking"); never a substitute for the sideband events in VoiceTurnResult. */
  subscribe(listener: (event: NormalizedVoiceEvent) => void): () => void;
}
