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
  /** Synthetic fixture selected at session creation. Optional for older stored sessions. */
  profile_id?: string;
  /** Demo ledger variant selected explicitly at session creation. */
  ledger_variant?: "classic" | "expanded";
  basis?: "synthetic";
  history_start?: IsoDate | null;
  history_end?: IsoDate | null;
  transaction_count?: number;
}

export interface DemoProfileOption {
  profile_id: string;
  label: string;
  description: string;
  basis: "synthetic";
}

export interface DemoProfilesResponse {
  profiles: DemoProfileOption[];
  basis: "synthetic";
}

export interface DemoLedgerTransaction {
  transaction_date: IsoDate;
  direction: "income" | "expense";
  amount_vnd: number;
  category: string;
  label: string;
}

export interface DemoLedgerMonth {
  month: string;
  income_vnd: number;
  expense_vnd: number;
  net_cashflow_vnd: number;
  closing_balance_vnd: number;
}

export interface DemoLedgerHistory {
  dataset: {
    profile_id: string;
    basis: "synthetic";
    seed_version: string;
    history_start: IsoDate;
    history_end: IsoDate;
    as_of: IsoDate;
    opening_balance_vnd: number;
    seed_snapshot_id: string;
    seed_snapshot_balance_vnd: number;
    transaction_count: number;
    reconciles_to_seed_snapshot: boolean;
  };
  monthly: DemoLedgerMonth[];
  transactions: DemoLedgerTransaction[];
}

export interface BillEligibleExpense {
  transaction_id: string;
  transaction_date: IsoDate;
  category: string;
  amount_vnd: number;
}

export interface BillEligibleExpensesResponse {
  snapshot_id: string;
  version: number;
  expenses: BillEligibleExpense[];
}

export interface BillParticipantInput {
  participant_id: string;
}

export interface BillItemInput {
  item_id: string;
  amount_vnd: number;
  owner_participant_ids: string[];
}

export interface BillSplitDraftRequest {
  source_transaction_id: string;
  payer_participant_id: string;
  participants: BillParticipantInput[];
  items: BillItemInput[];
  base_snapshot_id: string;
  base_version: number;
}

export interface BillParticipantShare {
  participant_id: string;
  share_vnd: number;
}

export interface BillItemShare {
  participant_id: string;
  share_vnd: number;
}

export interface BillSplitPreviewItem {
  item_id: string;
  amount_vnd: number;
  shares: BillItemShare[];
}

export interface BillSplitPreview {
  source_transaction_id: string;
  source_transaction_date: IsoDate;
  source_category: string;
  total_vnd: number;
  payer_participant_id: string;
  payer_share_vnd: number;
  receivable_vnd: number;
  cash_movement_added: false;
  participants: BillParticipantShare[];
  items: BillSplitPreviewItem[];
}

export interface BillSplitDraftResponse {
  bill_draft_id: string;
  status: "pending";
  base_snapshot_id: string;
  base_version: number;
  preview: BillSplitPreview;
}

export interface BillSplitReceipt {
  bill_draft_id: string;
  status: "committed";
  version: number;
  source_transaction_id: string;
  receivable_id: string;
  total_vnd: number;
  payer_share_vnd: number;
  receivable_vnd: number;
  cash_movement_added: false;
  participants: BillParticipantShare[];
  items: BillSplitPreviewItem[];
  committed_at: string;
}

export interface ReconciliationEntryInput {
  entry_id: string;
  direction: "income" | "expense";
  amount_vnd: number;
  category: string;
}

export interface ReconciliationDraftRequest {
  base_snapshot_id: string;
  base_version: number;
  transaction_date: IsoDate;
  entries: ReconciliationEntryInput[];
}

export interface ReconciliationTotals {
  income_vnd: number;
  expense_vnd: number;
  net_vnd: number;
}

export interface ReconciliationPreview {
  transaction_date: IsoDate;
  planned: ReconciliationTotals | null;
  actual: ReconciliationTotals;
  projected_actual: ReconciliationTotals;
  variance: ReconciliationTotals | null;
}

export interface ReconciliationDraftResponse {
  draft_id: string;
  status: "pending";
  base_snapshot_id: string;
  base_version: number;
  preview: ReconciliationPreview;
}

export interface ReconciliationReceipt {
  draft_id: string;
  status: "committed";
  version: number;
  transaction_ids: string[];
  transaction_count: number;
  committed_at: string;
}

export interface QueryMetricRequest {
  metric: "total_income" | "actual_expense";
  source: "ledger";
  period: string;
  group_by: "month";
  metric_version?: "v1" | "v2";
}

export interface MetricGroup {
  key: string;
  value: number;
}

export interface QueryMetricResult {
  session_id: string;
  snapshot_id: string;
  metric: "total_income" | "actual_expense";
  metric_version: "v1" | "v2";
  value: number | null;
  unit: "vnd";
  period: string;
  period_start: IsoDate;
  period_end: IsoDate;
  filters: Record<string, string>;
  compare_period: string | null;
  compare_value: number | null;
  delta: number | null;
  source: "ledger";
  basis: "synthetic";
  seed_version: string;
  history_scope: "seed_only" | "seed_plus_confirmed_reconciliation";
  group_by: "month";
  groups: MetricGroup[];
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
  /**
   * Server-generated row id. Never sent by the client in a
   * `ProfileDraftRequest` (ids are always assigned on confirm), but
   * `GET /profile` has echoed it back on every goal since B06 (see
   * `docs/codemap.md`'s `_load_profile()` note) so F06's plan-draft UI can
   * label a goal-optimizer `allocation`/`unmet_goals` entry by name.
   */
  id?: string;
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

/**
 * A committed plan row, per `GET /plans` (`repository.list_plans()` in
 * `services/api/fintwin/app.py`). `result` is whatever the originating
 * scenario's result was — a purchase scenario's `SimulatePurchaseResult` or
 * a goal-optimizer scenario's `OptimizationScenarioResult` — the wire
 * response carries no separate tag, so a renderer narrows by shape (see
 * `components/workspace/payloads.ts`'s `isPurchaseOptionResult`/
 * `isOptimizationOptionResult`, which this shape also satisfies).
 * `previous_plan_id` is additive since B07.3: null for a normally-confirmed
 * plan, set to the restored-from plan's id when this plan was committed from
 * a `POST /plans/{plan_id}/restore-drafts` draft. Plans are append-only — the
 * row a `previous_plan_id` points at is never itself mutated.
 */
export interface Plan {
  id: string;
  draft_id: string;
  previous_plan_id: string | null;
  result: SimulatePurchaseResult | OptimizationScenarioResult;
  version: number;
  created_at: string;
}

export interface PlansListResponse {
  plans: Plan[];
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
  scenario_ids: string[]; // 2..5, distinct
  horizon_date: IsoDate;
}

/**
 * A goal-optimizer scenario's stored result, exactly as
 * `services/api/fintwin/optimizer.py`'s `optimize_goals()` returns it (and
 * as `POST /tools/optimize-goals` stores it verbatim into `ScenarioResult.
 * result`). `allocation` is a `goal_id -> allocated VND` map, not an array;
 * `unmet_goals` carries a human reason per goal, not bare IDs.
 */
export interface OptimizationScenarioResult {
  snapshot_id: string;
  horizon_date: IsoDate;
  feasible: boolean;
  reason: string | null;
  reserve_vnd: number;
  minimum_balance_vnd: number;
  allocation: Record<string, number>;
  unmet_goals: Array<{
    goal_id: string;
    name: string;
    shortfall_remaining_vnd: number;
    reason: string;
  }>;
}

export interface CompareOptionsOption {
  scenario_id: string;
  /** Raw request this scenario was created from (purchase params or `{horizon_date, goal_ids}`). */
  assumptions: Record<string, unknown>;
  /** Either a purchase scenario's `SimulatePurchaseResult` or an optimization scenario's result above. */
  result: SimulatePurchaseResult | OptimizationScenarioResult;
  created_at: string;
}

/**
 * Corrected for F04.4 against the live `POST /tools/compare-options` route
 * in `services/api/fintwin/app.py` (read directly, not assumed from
 * docs/api-contract.md, since a parallel B07 slice may be editing that
 * doc's v0.2 section). The previous shape here (`options[].total_cost_vnd` /
 * `minimum_balance_vnd` / `reserve_violation` flat fields) did not match
 * anything the backend actually returns; the real response nests each
 * scenario's full stored `assumptions`/`result` and adds `assumptions_note`.
 */
export interface CompareOptionsResult {
  snapshot_id: string;
  horizon_date: IsoDate;
  options: CompareOptionsOption[];
  assumptions_note: string;
}

/**
 * Corrected for F04.4: the live route takes only `horizon_date` — every
 * goal in the profile's current snapshot is considered, and there is no
 * `goal_ids` filter despite the proposed v0.2 shape in
 * docs/api-contract.md still listing one as of this slice (see
 * `services/api/fintwin/app.py`'s `OptimizeGoalsRequest`).
 */
export interface OptimizeGoalsRequest {
  horizon_date: IsoDate;
}

/**
 * Corrected for F04.4: the live route returns the same `ScenarioResult`
 * envelope as `/tools/simulate-purchase` (`scenario_id`, `snapshot_id`,
 * `assumptions`, `result`, `created_at`), with `result` being
 * `OptimizationScenarioResult` above rather than a bespoke flat shape.
 */
export interface OptimizeGoalsResult {
  scenario_id: string;
  snapshot_id: string;
  assumptions: Record<string, unknown>;
  result: OptimizationScenarioResult;
  created_at: string;
}

export interface PlanDraftRequest {
  scenario_id: string;
  note: string; // can be empty, max 500 chars
  base_snapshot_id: string;
  base_version: number;
}

/**
 * The real shape `POST /plans/drafts` returns in `preview`
 * (`services/api/fintwin/app.py`'s `create_plan_draft`, lines ~696-702) —
 * NOT a `ScenarioResult` (no `created_at`/`snapshot_id` here; `scenario_kind`
 * and the draft's own `note` are added instead). Re-derived entirely
 * server-side from the stored scenario on every draft creation, never from
 * anything the client resends.
 */
export interface PlanDraftPreview {
  scenario_id: string;
  scenario_kind: string;
  assumptions: Record<string, unknown>;
  result: SimulatePurchaseResult | OptimizationScenarioResult;
  note: string;
}

export interface PlanDraftResponse {
  draft_id: string;
  status: "pending";
  base_snapshot_id: string;
  base_version: number;
  preview: PlanDraftPreview;
}

/**
 * `POST /plans/{plan_id}/restore-drafts` takes `plan_id` only in the URL
 * path — the route (`restore_plan_draft` in `app.py`) declares no request
 * body model at all, so there is no request type to send here.
 */
export interface RestoreDraftResponse {
  draft_id: string;
  status: "pending";
  base_snapshot_id: string;
  base_version: number;
  /** The restored-from plan's own flat committed result (`plans.result_json`
   * verbatim) — not wrapped in a `ScenarioResult`/`PlanDraftPreview` envelope. */
  preview: SimulatePurchaseResult | OptimizationScenarioResult;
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
  snapshot_id: string;
  /** Optional client UUID used to replay the exact same turn after a lost response. */
  request_id?: string;
  /** Server-issued cursor for a multi-turn workflow; both fields travel together. */
  workflow_id?: string;
  workflow_revision?: number;
}

export interface AgentWorkflowGoal {
  goal_id: string;
  name: string;
  target_vnd: number;
  funded_vnd: number;
  deadline: IsoDate;
  priority: number;
  hard_deadline: boolean;
}

export interface AgentWorkflowForecast {
  source: string;
  source_table?: "ledger_transactions" | "ledger_transactions+ledger_reconciliation_entries";
  history_scope?: "seed_only" | "seed_plus_confirmed_reconciliation";
  basis: "synthetic";
  cutoff: IsoDate;
  seed_version: string;
  model_version: string;
  method: string;
  training_months: [string, string, string];
  [key: string]: unknown;
}

export interface AgentWorkflowDetails {
  status: "collecting" | "comparison_ready" | "awaiting_confirmation" | "completed";
  snapshot_id: string;
  base_version: number;
  missing_fields: string[];
  available_goals: AgentWorkflowGoal[];
  selected_goal_id: string | null;
  horizon_date: IsoDate | null;
  forecast: AgentWorkflowForecast | null;
  scenario_ids: string[];
  draft_id: string | null;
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
  schema_version: 1;
  session_id: string;
  turn_id: number;
  snapshot_id: string;
  assistant_text: string;
  events: UiEventEnvelope[];
  /** Server-owned workflow cursor. Null for a non-planning v0.6 turn. */
  workflow_id?: string | null;
  workflow_revision?: number | null;
  workflow?: AgentWorkflowDetails | null;
}

/** Reply of POST /voice/transcribe. An empty transcript means nothing was heard clearly. */
export interface VoiceTranscribeResponse {
  transcript: string;
}

export interface ReadyzResponse {
  status: "ready";
}
