/**
 * Typed API client for the full FinTwin Live contract (docs/api-contract.md).
 *
 * Usage: `import { api, ApiError } from "../api";`
 *
 * Every function here is a thin, typed wrapper over `request()` in
 * `./client.ts`, which centralizes bearer attachment, timeouts and
 * 401/404/409/422/429/5xx handling. Nothing in this module computes a final
 * money figure — amounts shown to the user must always come straight from a
 * server response, formatted (not recomputed) for display.
 *
 * v0.1 functions call routes that exist in `services/api/fintwin/app.py`
 * today. v0.2 functions match the locked-but-unimplemented shapes in
 * api-contract.md's "Wire shape v0.2" section — calling them against the
 * current backend will 404 until BE ships the corresponding route. Each
 * function's doc comment says which bucket it's in.
 */

export { ApiError, API_BASE_URL, onUnauthorized } from "./client";
export type { ApiErrorCode, RequestOptions } from "./client";
export * from "./types";

import * as session from "./session";
import * as profile from "./profile";
import * as tools from "./tools";
import * as plans from "./plans";
import * as realtime from "./realtime";
import * as bills from "./bills";
import * as reconciliation from "./reconciliation";
import * as conversations from "./conversations";

export const api = {
  createSession: session.createDemoSession,
  getDemoProfiles: session.getDemoProfiles,
  getDemoLedgerHistory: session.getDemoLedgerHistory,
  getHealth: session.getHealth,
  getReadyz: session.getReadyz,

  getProfile: profile.getProfile,
  createProfileDraft: profile.createProfileDraft,
  confirmProfileDraft: profile.confirmProfileDraft,

  safeToSpend: tools.safeToSpend,
  simulatePurchase: tools.simulatePurchase,
  financialSummary: tools.financialSummary,
  compareOptions: tools.compareOptions,
  optimizeGoals: tools.optimizeGoals,
  queryMetric: tools.queryMetric,

  createPlanDraft: plans.createPlanDraft,
  confirmPlan: plans.confirmPlan,
  listPlans: plans.listPlans,
  restorePlanDraft: plans.restorePlanDraft,

  createRealtimeSession: realtime.createRealtimeSession,
  closeRealtimeSession: realtime.closeRealtimeSession,
  postAgentTurn: realtime.postAgentTurn,
  listConversations: conversations.listConversations,
  createConversation: conversations.createConversation,
  deleteConversation: conversations.deleteConversation,
  getConversation: conversations.getConversation,
  postConversationTurn: conversations.postConversationTurn,
  uploadConversationImage: conversations.uploadConversationImage,

  getBillEligibleExpenses: bills.getBillEligibleExpenses,
  readBillImage: bills.readBillImage,
  createBillSplitDraft: bills.createBillSplitDraft,
  confirmBillSplit: bills.confirmBillSplit,

  createReconciliationDraft: reconciliation.createReconciliationDraft,
  confirmReconciliationDraft: reconciliation.confirmReconciliationDraft,
};
