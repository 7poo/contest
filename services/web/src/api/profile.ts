import { request } from "./client";
import type { Profile, ProfileDraftRequest, ProfileDraftResponse, Receipt } from "./types";

/**
 * GET /profile — implemented. Returns the flat current-snapshot shape
 * (`_load_profile()` in services/api/fintwin/app.py), not a nested
 * `{snapshot, version}` object.
 */
export function getProfile(token: string, signal?: AbortSignal): Promise<Profile> {
  return request<Profile>("/profile", { method: "GET", token, signal });
}

/**
 * POST /profile/drafts — implemented since B04. Whole-profile replacement
 * (not a patch): send the full edited profile built from a fetched
 * `GET /profile` snapshot, plus `base_snapshot_id`/`base_version` so the
 * server can reject (409) a stale edit. Creating a draft never changes
 * `GET /profile` — only a later explicit confirm does that.
 *
 * NOTE: there is no `PATCH /profile` any more — B04 removed that
 * direct-write route outright (it now 405s). This draft/confirm pair is the
 * only way to change balance/reserve/items/goals; do not add a call site
 * that hits `PATCH /profile`.
 */
export function createProfileDraft(
  token: string,
  draft: ProfileDraftRequest,
  signal?: AbortSignal,
): Promise<ProfileDraftResponse> {
  return request<ProfileDraftResponse>("/profile/drafts", { method: "POST", token, body: draft, signal });
}

/**
 * POST /profile/drafts/{draft_id}/confirm — implemented since B04. Requires
 * an Idempotency-Key created once per draft (crypto.randomUUID()) and reused
 * across retries so a double click or a retried request after a dropped
 * connection never applies the same draft twice. Only ever called from an
 * explicit "Xác nhận" tap — never from a spoken/model confirmation.
 */
export function confirmProfileDraft(
  token: string,
  draftId: string,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<Receipt> {
  return request<Receipt>(`/profile/drafts/${encodeURIComponent(draftId)}/confirm`, {
    method: "POST",
    token,
    body: {},
    idempotencyKey,
    signal,
  });
}
