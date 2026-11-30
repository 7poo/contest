import { request } from "./client";
import type {
  ReconciliationDraftRequest,
  ReconciliationDraftResponse,
  ReconciliationReceipt,
} from "./types";

/** POST /ledger/reconciliation/drafts — structured day preview, no ledger write. */
export function createReconciliationDraft(
  token: string,
  body: ReconciliationDraftRequest,
  signal?: AbortSignal,
): Promise<ReconciliationDraftResponse> {
  return request<ReconciliationDraftResponse>("/ledger/reconciliation/drafts", { method: "POST", token, body, signal });
}

/** POST /ledger/reconciliation/drafts/{id}/confirm — UI-confirmed, idempotent ledger write. */
export function confirmReconciliationDraft(
  token: string,
  draftId: string,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<ReconciliationReceipt> {
  return request<ReconciliationReceipt>(`/ledger/reconciliation/drafts/${encodeURIComponent(draftId)}/confirm`, {
    method: "POST",
    token,
    idempotencyKey,
    signal,
  });
}
