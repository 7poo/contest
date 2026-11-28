import { request } from "./client";
import type {
  ConfirmResponseV01,
  DraftRequest,
  DraftResponseV01,
  PlanDraftRequest,
  PlanDraftResponse,
  PlansListResponse,
  Receipt,
  RestoreDraftRequest,
} from "./types";

/**
 * POST /plans/drafts — v0.1, implemented. Computes a scenario once and stores
 * it pending; nothing is committed to the plans table until confirm() below.
 */
export function createPlanDraft(
  token: string,
  draft: DraftRequest,
  signal?: AbortSignal,
): Promise<DraftResponseV01> {
  return request<DraftResponseV01>("/plans/drafts", { method: "POST", token, body: draft, signal });
}

/**
 * POST /plans/{draft_id}/confirm — v0.1, implemented. The only commit path in
 * the whole app (see docs/codemap.md). Requires a client-generated
 * Idempotency-Key created once per draft and reused across retries/reloads
 * within the same tab so a double click or a retried request after a dropped
 * connection never creates a second plan.
 */
export function confirmPlan(
  token: string,
  draftId: string,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<ConfirmResponseV01> {
  return request<ConfirmResponseV01>(`/plans/${encodeURIComponent(draftId)}/confirm`, {
    method: "POST",
    token,
    body: {},
    idempotencyKey,
    signal,
  });
}

/** GET /plans — v0.1, implemented. */
export function listPlans(token: string, signal?: AbortSignal): Promise<PlansListResponse> {
  return request<PlansListResponse>("/plans", { method: "GET", token, signal });
}

/**
 * POST /plans/{plan_id}/restore-drafts — v0.2 proposed, NOT implemented.
 * Creates a new draft from an old committed plan; still requires the normal
 * confirm() call (with a fresh Idempotency-Key) after UI preview.
 */
export function restorePlanDraft(
  token: string,
  planId: string,
  body: RestoreDraftRequest,
  signal?: AbortSignal,
): Promise<PlanDraftResponse> {
  return request<PlanDraftResponse>(`/plans/${encodeURIComponent(planId)}/restore-drafts`, {
    method: "POST",
    token,
    body,
    signal,
  });
}

/**
 * POST /plans/{draft_id}/confirm against a v0.2 PlanDraftResponse draft —
 * same route shape as confirmPlan above; kept as a distinct name so call
 * sites reading v0.2 drafts stay explicit about which draft shape they hold.
 */
export function confirmPlanDraftV02(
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

export type { PlanDraftRequest };
