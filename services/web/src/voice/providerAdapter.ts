import type { AgentTurnResponse } from "../api";

/**
 * Provider adapter boundary (F07/F05.3 slice). This file types the shape a
 * real realtime voice provider adapter (GPT-Live/Gemini Live, per
 * docs/architecture.md section 6-7) would have to implement. No real
 * provider is wired up anywhere in this repo: there is no provider
 * credential in this environment to test against (see HANDOFF.md). This
 * module exists so the fallback path (fallbackAdapter.ts) and a future real
 * adapter share one interface, instead of the UI branching on "do we have
 * voice or not" ad hoc.
 *
 * Normalized event names mirror docs/architecture.md section 7's adapter
 * contract ("Đầu ra: turn.started, turn.interrupted, tool.requested,
 * tool.completed, transcript và event phát âm thanh") — this file does not
 * invent new event semantics.
 *
 * Sideband: a real adapter's "tool.completed" is expected to carry the same
 * `UiEventEnvelope[]` shape the text gateway already returns from
 * `POST /agent/turns` (see services/web/src/api/types.ts). That envelope is
 * what state/eventReducer.ts validates and what state/chat.ts renders — a
 * voice adapter does not get its own reducer or its own allowlist. This
 * keeps "render only allowlisted structured components" (AGENTS.md) true
 * for voice the same way it is already true for text.
 */

/** Why the caller is using (or had to fall back to) the text-only adapter. */
export type FallbackReason =
  | "no_provider_configured"
  | "mic_permission_denied"
  | "mic_unavailable"
  | "webrtc_connect_failed"
  | "provider_disconnected"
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
}

export interface VoiceUserTurnInput {
  /**
   * For the text fallback this is the literal typed text. For a real
   * adapter this would be the provider's already-transcribed final
   * utterance — this boundary never asks the browser to transcribe audio
   * itself.
   */
  text: string;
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
  readonly kind: "realtime-provider" | "text-fallback";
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

/**
 * Minimal shape of what a real provider's short-lived credential exchange
 * would need, matching docs/api-contract.md's proposed (not implemented)
 * `POST /realtime/session`: the browser never holds a provider API key, only
 * ever an SDP answer plus an internal realtime session id minted by the
 * backend after session auth. This type exists only so a future real
 * adapter has something to target; nothing in this repo calls a live
 * `/realtime/session` backend route (that is a Backend/data-owned route,
 * out of scope here — see services/web/src/api/realtime.ts's existing
 * `createRealtimeSession` stub, which already 404s against today's API by
 * design).
 */
export interface RealtimeSessionHandshake {
  sdpOffer: string;
  sdpAnswer: string;
  realtimeSessionId: string;
}
