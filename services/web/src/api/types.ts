/**
 * Typed wire shapes for the FinTwin Live API, per docs/api-contract.md.
 *
 * Money fields are always integer VND (no decimals). Dates are `YYYY-MM-DD`
 * calendar dates in Asia/Ho_Chi_Minh. Nothing in this file computes a final
 * money figure — these are plain response/request shapes the server fills in.
 *
 * Two layers are modeled:
 *  - "v0.1" types match what `services/api/fintwin/app.py` actually implements
 *    today (see docs/codemap.md). The FE shell already calls these.
 *  - "v0.2 (proposed)" types match the locked wire shapes under "Wire shape
 *    v0.2" in docs/api-contract.md. Those routes are NOT implemented in the
 *    backend yet (see docs/release-gates.md — G2 PARTIAL). The client methods
 *    for them exist so F03+ can wire UI without re-deriving the contract, but
 *    calling them against today's API will 404 until BE ships B03–B06.
 */

export type IsoDate = string; // YYYY-MM-DD, Asia/Ho_Chi_Minh calendar date.
export type PaymentType = "cash" | "installment" | "defer";

// ---------------------------------------------------------------------------
// Session (v0.1 — implemented)
// ---------------------------------------------------------------------------

export interface Session {
  session_id: string;
  snapshot_id: string;
  version: number;
  /** Bearer token, returned once by POST /demo/session. Never logged. */
  token: string;
}

// ---------------------------------------------------------------------------
// Profile / snapshot — implemented by the B04 PostgreSQL-backed `app.py`.
//
// `GET /profile` returns a flat shape (snapshot fields alongside
// `snapshot_id`/`version`), not a nested `{snapshot, version}` — read
// straight from `_load_profile()` in services/api/fintwin/app.py. There is
// no PATCH /profile any more (B04 removed it outright; it now 405s). The
// only way to change balance/reserve/items/goals is the draft/confirm pair
// below (`ProfileDraftRequest` -> `POST /profile/drafts` -> preview ->
// explicit "Xác nhận" tap -> `POST /profile/drafts/{id}/confirm`).
// ---------------------------------------------------------------------------

export type Recurrence = "none" | "monthly";

export interface CashflowItemInput {
  kind: "income" | "expense";
  amount_vnd: number; // always positive; `kind` carries the sign
  due_date: IsoDate;
  label: string;
  recurrence?: Recurrence; // default "none"
  essential?: boolean; // default false
}

export interface GoalInput {
  name: string;
  target_vnd: number;
  funded_vnd: number;
  deadline: IsoDate;
  priority: 1 | 2 | 3 | 4 | 5;
  hard_deadline?: boolean; // default false
}

export interface Profile {
  snapshot_id: string;
  version: number;
  as_of: IsoDate;
  balance_vnd: number;
  reserve_vnd: number;
  items: CashflowItemInput[];
  goals: GoalInput[];
}

// ---------------------------------------------------------------------------
// safe-to-spend / simulate-purchase (v0.1 — implemented)
// ---------------------------------------------------------------------------

export interface CashPoint {
  date: IsoDate;
  balance_vnd: number;
  reserve_gap_vnd: number;
}

export interface SafeSpendRequest {
  horizon_date: IsoDate;
}

export interface SafeSpend {
  snapshot_id: string;
  horizon_date: IsoDate;
  available_vnd: number;
  shortfall_vnd: number;
  minimum_balance_vnd: number;
  reserve_vnd: number;
  series: CashPoint[];
}

export interface SimulatePurchaseRequest {
  amount_vnd: number;
  payment_type: PaymentType;
  purchase_date: IsoDate;
  horizon_date: IsoDate;
  /** Required (and only valid) for payment_type === "installment". */
  term_months?: number;
  total_fees_vnd?: number;
  first_due_date?: IsoDate;
}

export interface SimulatePurchaseResult {
  snapshot_id: string;
  payment_type: PaymentType;
  amount_vnd: number;
  total_cost_vnd: number;
  fees_vnd: number;
  minimum_balance_vnd: number;
  reserve_shortfall_vnd: number;
  schedule: Array<{ date: IsoDate; amount_vnd: number }>;
  series: CashPoint[];
}

export interface DraftRequest extends SimulatePurchaseRequest {
  note?: string;
}

export interface DraftResponseV01 {
  draft_id: string;
  base_version: number;
  status: "pending";
  result: SimulatePurchaseResult;
}

export interface ConfirmResponseV01 {
  plan_id: string;
  draft_id: string;
  status: "committed";
}

export interface PlanV01 {
  id: string;
  draft_id: string;
  result: SimulatePurchaseResult;
  version: number;
  created_at: string;
}

export interface PlansListResponse {
  plans: PlanV01[];
}

// ---------------------------------------------------------------------------
// v0.2 proposed wire shapes — profile draft/confirm below is implemented
// (see note above `Profile`); the rest of this section (scenario/compare/
// optimize/realtime/agent) is still NOT implemented in the backend.
// ---------------------------------------------------------------------------

export interface ProfileDraftRequest {
  balance_vnd: number;
  reserve_vnd: number;
  as_of: IsoDate;
  items: CashflowItemInput[];
  goals: GoalInput[];
  base_snapshot_id: string;
  base_version: number;
}

export interface ProfilePreview {
  balance_vnd: number;
  reserve_vnd: number;
  as_of: IsoDate;
  items: CashflowItemInput[];
  goals: GoalInput[];
}

export interface ProfileDraftResponse {
  draft_id: string;
  status: "pending";
  base_snapshot_id: string;
  base_version: number;
  preview: ProfilePreview;
}

export interface Receipt {
  draft_id: string;
  status: "committed";
  version: number;
  committed_at: string;
  /** Present on profile-draft receipts. */
  profile_snapshot_id?: string;
  /** Present on plan-draft receipts. */
  plan_id?: string;
}

export interface ScenarioResult {
  scenario_id: string;
  snapshot_id: string;
  assumptions: Record<string, unknown>;
  result: SimulatePurchaseResult;
  created_at: string;
}

export interface FinancialSummaryRequest {
  horizon_date: IsoDate;
}

export interface FinancialSummary {
  snapshot_id: string;
  as_of: IsoDate;
  balance_vnd: number;
  reserve_vnd: number;
  available_vnd: number;
  shortfall_vnd: number;
  minimum_balance_vnd: number;
  series: CashPoint[];
}

export interface CompareOptionsRequest {
  scenario_ids: string[]; // 2..5
  horizon_date: IsoDate;
}

export interface CompareOptionsResult {
  snapshot_id: string;
  options: Array<{
    scenario_id: string;
    total_cost_vnd: number;
    minimum_balance_vnd: number;
    reserve_violation: boolean;
  }>;
}

export interface OptimizeGoalsRequest {
  goal_ids: string[];
  horizon_date: IsoDate;
}

export interface OptimizeGoalsResult {
  scenario_id: string;
  snapshot_id: string;
  feasible: boolean;
  allocation: Array<{ goal_id: string; allocated_vnd: number }>;
  unmet_goals: string[];
  reason?: string;
}

export interface PlanDraftRequest {
  scenario_id: string;
  note: string; // can be empty, max 500 chars
  base_snapshot_id: string;
  base_version: number;
}

export interface PlanDraftResponse {
  draft_id: string;
  status: "pending";
  base_snapshot_id: string;
  base_version: number;
  preview: ScenarioResult;
}

export interface RestoreDraftRequest {
  plan_id: string;
}

export interface RealtimeSessionRequest {
  sdp_offer: string;
}

export interface RealtimeSessionResponse {
  sdp_answer: string;
  realtime_session_id: string;
}

export interface AgentTurnRequest {
  input_text: string;
}

export interface UiEventEnvelope {
  schema_version: 1;
  session_id: string;
  turn_id: number;
  tool_call_id: string;
  snapshot_id: string;
  type: "ui.cashflow" | "ui.comparison" | "ui.draft" | "plan.committed" | "tool.failed";
  payload: Record<string, unknown>;
}

export interface AgentTurnResponse {
  turn_id: number;
  assistant_text: string;
  events: UiEventEnvelope[];
}

export interface ReadyzResponse {
  status: "ready";
}
