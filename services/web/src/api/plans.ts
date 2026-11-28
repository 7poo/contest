import { request } from "./client";
import type { PlanDraftRequest, PlanDraftResponse, PlansListResponse, Receipt, RestoreDraftResponse } from "./types";

/**
 * POST /plans/drafts — implemented since B07.1 (hard cutover from the old
 * flat purchase-parameter shape; see docs/codemap.md and HANDOFF.md's B07
 * entry). A plan draft is always built from an already-computed-and-stored
 * `scenario_id` (returned by `POST /tools/simulate-purchase` or
 * `POST /tools/optimize-goals`) plus the caller's current
 * `base_snapshot_id`/`base_version` — there is no money field here for an
 * untrusted caller to tamper with; the server re-derives `preview` entirely
 * from the stored scenario. Creating a draft never writes to `plans`.
 */
export function createPlanDraft(
  token: string,
  draft: PlanDraftRequest,
  signal?: AbortSignal,
): Promise<PlanDraftResponse> {
  return request<PlanDraftResponse>("/plans/drafts", { method: "POST", token, body: draft, signal });
}

/**
 * POST /plans/{draft_id}/confirm — the only commit path for a plan draft
 * (profile drafts have their own confirm in `profile.ts`). Requires a
 * client-generated Idempotency-Key created once per draft and reused across
 * retries/reloads within the same tab (F06.2), so a double click or a
 * retried request after a dropped connection never creates a second plan —
 * the server returns the same `Receipt` byte-for-byte on a replay instead of
 * an error, so callers do not need special-case handling for that case.
 * Works for both a normal plan draft and a restore draft (same route,
 * `kind IN ('plan', 'restore')` server-side).
 */
export function confirmPlan(
  token: string,
  draftId: string,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<Receipt> {
  return request<Receipt>(`/plans/${encodeURIComponent(draftId)}/confirm`, {
    method: "POST",
    token,
    body: {},
    idempotencyKey,
    signal,
  });
}

/** GET /plans — implemented. Returns every plan committed by this session, oldest first. */
export function listPlans(token: string, signal?: AbortSignal): Promise<PlansListResponse> {
  return request<PlansListResponse>("/plans", { method: "GET", token, signal });
}

/**
 * POST /plans/{plan_id}/restore-drafts — implemented since B07.3. Creates a
 * new *pending* draft (`kind='restore'`) from an existing committed plan
 * owned by the caller's session (404, not revealing existence, if it belongs
 * to another session or doesn't exist). The route takes no request body —
 * `plan_id` is the only input, already in the URL. Still requires the normal
 * `confirmPlan()` call above (with a fresh Idempotency-Key) after an explicit
 * UI preview/confirm tap (F06.4) — restoring never auto-confirms. A stale
 * current snapshot/version surfaces as 409 from this call itself, before any
 * draft is created.
 */
export function restorePlanDraft(
  token: string,
  planId: string,
  signal?: AbortSignal,
): Promise<RestoreDraftResponse> {
  return request<RestoreDraftResponse>(`/plans/${encodeURIComponent(planId)}/restore-drafts`, {
    method: "POST",
    token,
    signal,
  });
}
