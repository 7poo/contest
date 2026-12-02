import { API_BASE_URL, ApiError, request } from "./client";
import type { AgentTurnRequest, AgentTurnResponse } from "./types";

/**
 * POST /agent/turns — one conversation turn (typed text or a voice transcript). The server
 * understands it, asks back or calls allowlisted finance tools, and returns the reply plus
 * UI events stamped with session/turn/snapshot. It can create a pending plan draft at most;
 * nothing is saved without the user's confirm tap.
 */
export function postAgentTurn(
  token: string,
  body: AgentTurnRequest,
  signal?: AbortSignal,
): Promise<AgentTurnResponse> {
  return request<AgentTurnResponse>("/agent/turns", { method: "POST", token, body, signal });
}

/**
 * POST /agent/speak — WAV audio of the assistant's reply for the session's latest turn.
 * 503 = the server has no speech engine (caller falls back to the browser voice / text);
 * 409 = that turn is no longer the latest.
 */
export async function speakTurn(token: string, turnId: number, signal?: AbortSignal): Promise<Blob> {
  const response = await fetch(`${API_BASE_URL}/agent/speak`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ turn_id: turnId }),
    signal,
  });
  if (!response.ok) {
    const code = response.status === 409 ? "conflict" : response.status >= 500 ? "server_error" : "unknown";
    throw new ApiError(response.status, code, `speak failed (${response.status})`);
  }
  return response.blob();
}
