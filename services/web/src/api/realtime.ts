import { ApiError, request } from "./client";
import type { AgentTurnRequest, AgentTurnResponse, RealtimeSessionResponse } from "./types";

const AGENT_TURN_TIMEOUT_MS = 20_000;
const AGENT_TURN_DEADLINE_MS = 25_000;
const AGENT_TURN_MAX_ATTEMPTS = 3;
const TURN_IN_PROGRESS_DETAIL = "agent turn is still processing; retry with the same request_id";

function waitBeforeRetry(delayMs: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const finish = (cause?: DOMException) => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
      if (cause) reject(cause);
      else resolve();
    };
    const abort = () => finish(new DOMException("Aborted", "AbortError"));
    const timer = setTimeout(() => finish(), delayMs);
    signal?.addEventListener("abort", abort, { once: true });
  });
}

function isRetryableAgentTurnFailure(cause: unknown): cause is ApiError {
  if (!(cause instanceof ApiError)) return false;
  if (cause.code === "timeout" || cause.code === "network_error") return true;
  return cause.status === 409 && cause.detail === TURN_IN_PROGRESS_DETAIL;
}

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
  return postTurn("/agent/turns", token, body, signal);
}

export function postTurn(
  path: string,
  token: string,
  body: AgentTurnRequest,
  signal?: AbortSignal,
): Promise<AgentTurnResponse> {
  // Mint once per logical turn so any transport retry replays the same UUID
  // and exact body. The field stays optional in the public wire type for old
  // clients, but this client always sends it.
  const requestBody: AgentTurnRequest = { ...body, request_id: body.request_id ?? crypto.randomUUID() };
  const deadline = Date.now() + AGENT_TURN_DEADLINE_MS;
  return (async () => {
    let lastFailure: unknown;
    for (let attempt = 0; ; attempt += 1) {
      const remainingMs = deadline - Date.now();
      if (remainingMs <= 0) throw lastFailure;
      try {
        return await request<AgentTurnResponse>(path, {
          method: "POST",
          token,
          body: requestBody,
          signal,
          timeoutMs: Math.min(AGENT_TURN_TIMEOUT_MS, remainingMs),
        });
      } catch (cause) {
        lastFailure = cause;
        if (
          attempt + 1 >= AGENT_TURN_MAX_ATTEMPTS ||
          signal?.aborted ||
          !isRetryableAgentTurnFailure(cause)
        ) {
          throw cause;
        }
        // A timed-out server turn may still be finishing. Brief backoff also
        // gives the API's replay receipt time to become available. The single
        // turn deadline bounds all attempts, including slow server budgets.
        const delayMs = 250 * (attempt + 1);
        if (Date.now() + delayMs >= deadline) throw cause;
        await waitBeforeRetry(delayMs, signal);
      }
    }
  })();
}
