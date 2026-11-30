import { request } from "./client";
import type { RealtimeSessionResponse } from "./types";

/**
 * POST /realtime/session — v0.2 proposed, NOT implemented (needs a provider key). The backend
 * would hold the provider API key and only hand the browser an SDP answer + an internal id.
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
