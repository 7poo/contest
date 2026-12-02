import { request } from "./client";
import type {
  BillEligibleExpensesResponse,
  BillSplitDraftRequest,
  BillSplitDraftResponse,
  BillSplitReceipt,
} from "./types";

export interface BillImageResult {
  items: { name: string; amount_vnd: number | null }[];
  total_vnd: number | null;
}

export function readBillImage(token: string, image: ArrayBuffer): Promise<BillImageResult> {
  return request<BillImageResult>("/bills/read-image", {
    method: "POST", token, rawBody: image, timeoutMs: 60_000,
  });
}

/** GET /bills/eligible-expenses — minimal owner-scoped source list for the bill workspace. */
export function getBillEligibleExpenses(
  token: string,
  signal?: AbortSignal,
): Promise<BillEligibleExpensesResponse> {
  return request<BillEligibleExpensesResponse>("/bills/eligible-expenses", { method: "GET", token, signal });
}

/** POST /bills/drafts — structured ownership preview; does not write ledger cash movement. */
export function createBillSplitDraft(
  token: string,
  body: BillSplitDraftRequest,
  signal?: AbortSignal,
): Promise<BillSplitDraftResponse> {
  return request<BillSplitDraftResponse>("/bills/drafts", { method: "POST", token, body, signal });
}

/** POST /bills/drafts/{id}/confirm — explicit UI action with stable idempotency key. */
export function confirmBillSplit(
  token: string,
  billDraftId: string,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<BillSplitReceipt> {
  return request<BillSplitReceipt>(`/bills/drafts/${encodeURIComponent(billDraftId)}/confirm`, {
    method: "POST",
    token,
    idempotencyKey,
    signal,
  });
}
