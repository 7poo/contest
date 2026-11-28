import { request } from "./client";
import type { AgentTurnRequest, AgentTurnResponse, RealtimeSessionResponse } from "./types";

/**
 * POST /realtime/session — v0.2 proposed, NOT implemented. Out of scope for
 * this slice (F07). The backend holds the provider API key and only ever
 * hands the browser an SDP answer + an internal realtime session id — never
 * the provider credential itself.
 */
export function createRealtimeSession(
  token: string,
  sdpOffer: string,
  signal?: AbortSignal,
): Promise<RealtimeSessionResponse> {
  return request<RealtimeSessionResponse>("/realtime/session", {
    method: "POST",
    token,
    body: { sdp_offer: sdpOffer },
    signal,
  });
}

/**
 * POST /agent/turns — v0.2 proposed, NOT implemented. Text fallback that
 * must route through the same tool router and the same UiEvent allowlist as
 * voice (see docs/architecture.md section 7). Out of scope for this slice
 * (F07); the current demo UI talks to /tools/safe-to-spend directly instead.
 */
export function postAgentTurn(
  token: string,
  body: AgentTurnRequest,
  signal?: AbortSignal,
): Promise<AgentTurnResponse> {
  return request<AgentTurnResponse>("/agent/turns", { method: "POST", token, body, signal });
}
