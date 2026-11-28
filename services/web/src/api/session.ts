import { request } from "./client";
import type { Session } from "./types";

/** POST /demo/session — v0.1, implemented. Creates an isolated demo snapshot. */
export function createDemoSession(signal?: AbortSignal): Promise<Session> {
  return request<Session>("/demo/session", { method: "POST", body: {}, signal });
}

/**
 * GET /readyz — v0.2 proposed, not implemented by the backend yet.
 * Readiness (DB + migration usable), distinct from GET /health (liveness).
 */
export function getReadyz(signal?: AbortSignal): Promise<{ status: "ready" }> {
  return request("/readyz", { method: "GET", signal });
}

export function getHealth(signal?: AbortSignal): Promise<{ status: "ok" }> {
  return request("/health", { method: "GET", signal });
}
