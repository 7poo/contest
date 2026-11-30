import { request } from "./client";
import type { AgentTurnRequest, AgentTurnResponse, RealtimeSessionResponse } from "./types";

/** Authenticated GA WebRTC handshake. The backend holds the provider key. */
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
    timeoutMs: 25_000,
  });
}

/** Close the owner-scoped provider call when the browser releases its peer. */
export function closeRealtimeSession(token: string, realtimeSessionId: string): Promise<void> {
  return request<void>(`/realtime/session/${encodeURIComponent(realtimeSessionId)}/close`, {
    method: "POST",
    token,
    timeoutMs: 5_000,
  });
}

/** POST /agent/turns — v0.6 deterministic text gateway contract. */
export function postAgentTurn(
  token: string,
  body: AgentTurnRequest,
  signal?: AbortSignal,
): Promise<AgentTurnResponse> {
  return request<AgentTurnResponse>("/agent/turns", { method: "POST", token, body, signal });
}
