import { request } from "./client";
import type { DemoLedgerHistory, DemoProfilesResponse, Session } from "./types";

/** GET /demo/profiles — fixed, non-sensitive synthetic fixture catalog. */
export function getDemoProfiles(signal?: AbortSignal): Promise<DemoProfilesResponse> {
  return request<DemoProfilesResponse>("/demo/profiles", { method: "GET", signal });
}

/** POST /demo/session — create an isolated profile and synthetic history. */
export function createDemoSession(
  profileId = "standard",
  ledgerVariant: "classic" | "expanded" = "classic",
  signal?: AbortSignal,
): Promise<Session> {
  return request<Session>("/demo/session", {
    method: "POST",
    body: { profile_id: profileId, ledger_variant: ledgerVariant },
    signal,
  });
}

/** GET /ledger/history — authenticated read-only view of this session's mock ledger. */
export function getDemoLedgerHistory(token: string, signal?: AbortSignal): Promise<DemoLedgerHistory> {
  return request<DemoLedgerHistory>("/ledger/history", { method: "GET", token, signal });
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
