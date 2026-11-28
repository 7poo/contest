import { request } from "./client";
import type {
  Profile,
  ProfileDraftRequest,
  ProfileDraftResponse,
  ProfilePatchRequest,
  ProfilePatchResponse,
  Receipt,
} from "./types";

/** GET /profile — v0.1, implemented. */
export function getProfile(token: string, signal?: AbortSignal): Promise<Profile> {
  return request<Profile>("/profile", { method: "GET", token, signal });
}

/**
 * PATCH /profile — v0.1, implemented today, but per docs/api-contract.md this
 * route writes directly and must stop being used for financial writes before
 * public release: "trước public release phải ngưng dùng route này để ghi tài
 * chính". Kept here only for the current demo shell; new UI should use the
 * draft/confirm pair below once the backend ships it (B03/B04), never this.
 * @deprecated Prefer createProfileDraft + confirmProfileDraft once available.
 */
export function patchProfileUnsafeDemoOnly(
  token: string,
  patch: ProfilePatchRequest,
  signal?: AbortSignal,
): Promise<ProfilePatchResponse> {
  return request<ProfilePatchResponse>("/profile", { method: "PATCH", token, body: patch, signal });
}

/**
 * POST /profile/drafts — v0.2 proposed, NOT implemented in the backend yet
 * (see docs/release-gates.md G2 PARTIAL). Out of scope for this slice (F03),
 * wired here so the contract doesn't drift between roles.
 */
export function createProfileDraft(
  token: string,
  draft: ProfileDraftRequest,
  signal?: AbortSignal,
): Promise<ProfileDraftResponse> {
  return request<ProfileDraftResponse>("/profile/drafts", { method: "POST", token, body: draft, signal });
}

/**
 * POST /profile/drafts/{draft_id}/confirm — v0.2 proposed, NOT implemented.
 * Requires an Idempotency-Key created once per draft and reused on retry.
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
