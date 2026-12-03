// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import ComparisonTable from "./ComparisonTable";

afterEach(() => cleanup());

// Mirrors a real POST /tools/compare-options response comparing a cash
// purchase (reserve_shortfall_vnd > 0, matching the frozen 25,000,000 cash
// fixture also used by CashflowPanel.test.tsx) against an installment
// purchase of the same amount that does not breach the reserve floor.
const PURCHASE_COMPARISON_PAYLOAD = {
  snapshot_id: "snap-1",
  horizon_date: "2027-11-29",
  assumptions_note: "Compares scenarios already simulated and stored for this session, snapshot and horizon.",
  options: [
    {
      scenario_id: "cash-scenario",
      assumptions: { amount_vnd: 25_000_000, payment_type: "cash", purchase_date: "2026-11-28" },
      created_at: "2026-11-28T00:00:00Z",
      result: {
        payment_type: "cash",
        amount_vnd: 25_000_000,
        total_cost_vnd: 25_000_000,
        fees_vnd: 0,
        minimum_balance_vnd: 2_000_000,
        reserve_shortfall_vnd: 13_000_000,
      },
    },
    {
      scenario_id: "installment-scenario",
      assumptions: {
        amount_vnd: 25_000_000,
        payment_type: "installment",
        purchase_date: "2026-11-28",
        term_months: 12,
        total_fees_vnd: 2_000_000,
        first_due_date: "2026-12-01",
      },
      created_at: "2026-11-28T00:05:00Z",
      result: {
        payment_type: "installment",
        amount_vnd: 25_000_000,
        total_cost_vnd: 27_000_000,
        fees_vnd: 2_000_000,
        minimum_balance_vnd: 18_000_000,
        reserve_shortfall_vnd: 0,
      },
    },
  ],
};

// Mirrors comparing a purchase scenario against an infeasible optimizer
// result (B06.4's "cashflow breaches reserve before any goal funding" case).
const OPTIMIZER_COMPARISON_PAYLOAD = {
  snapshot_id: "snap-1",
  horizon_date: "2027-11-29",
  assumptions_note: "Compares scenarios already simulated and stored for this session, snapshot and horizon.",
  options: [
    {
      scenario_id: "cash-scenario",
      assumptions: { amount_vnd: 5_000_000, payment_type: "cash", purchase_date: "2026-11-28" },
      created_at: "2026-11-28T00:00:00Z",
      result: {
        payment_type: "cash",
        amount_vnd: 5_000_000,
        total_cost_vnd: 5_000_000,
        fees_vnd: 0,
        minimum_balance_vnd: 22_000_000,
        reserve_shortfall_vnd: 0,
      },
    },
    {
      scenario_id: "optimizer-scenario",
      assumptions: { horizon_date: "2027-11-29", goal_ids: ["goal-1"] },
      created_at: "2026-11-28T00:10:00Z",
      result: {
        feasible: false,
        reason: "projected cashflow already breaches the reserve floor by 1,000,000 VND before any goal funding",
        reserve_vnd: 15_000_000,
        minimum_balance_vnd: 14_000_000,
        allocation: { "goal-1": 0 },
        unmet_goals: [
          {
            goal_id: "goal-1",
            name: "demo emergency top-up",
            shortfall_remaining_vnd: 20_000_000,
            reason: "baseline cashflow (ignoring every goal) already breaches the reserve floor",
          },
        ],
      },
    },
  ],
};

const PLANNING_FORECAST = {
  source: "ledger_transactions",
  source_table: "ledger_transactions",
  basis: "synthetic",
  cutoff: "2026-10-31",
  seed_version: "demo-ledger-v2",
  model_version: "rolling_median_3m_v1",
  method: "median_last_3_complete_months",
  training_months: ["2026-08", "2026-09", "2026-10"],
};

const PLANNING_COMPARISON_PAYLOAD = {
  snapshot_id: "snap-1",
  horizon_date: "2027-10-01",
  assumptions_note: "Two planning options from the current workflow.",
  workflow_id: "workflow-1",
  workflow_revision: 1,
  options: [
    {
      scenario_id: "internal-scenario-a",
      assumptions: { horizon_date: "2027-10-01", goal_ids: ["goal-1", "goal-2"], forecast: PLANNING_FORECAST },
      created_at: "2026-11-28T00:00:00Z",
      result: {
        feasible: true,
        reason: null,
        reserve_vnd: 15_000_000,
        minimum_balance_vnd: 18_000_000,
        allocation: { "goal-1": 10_000_000, "goal-2": 1_000_000 },
        unmet_goals: [],
      },
    },
    {
      scenario_id: "internal-scenario-b",
      assumptions: { horizon_date: "2027-10-01", goal_ids: ["goal-1", "goal-2"], forecast: PLANNING_FORECAST },
      created_at: "2026-11-28T00:00:00Z",
      result: {
        feasible: true,
        reason: null,
        reserve_vnd: 15_000_000,
        minimum_balance_vnd: 18_000_000,
        allocation: { "goal-1": 7_000_000, "goal-2": 4_000_000 },
        unmet_goals: [],
      },
    },
  ],
};

const VERIFIED_PLANNING_COMPARISON = {
  ...PLANNING_COMPARISON_PAYLOAD,
  allocation_deltas: [{
    goal_id: "goal-1", name: "Quỹ dự phòng", baseline_option_vnd: 10_000_000,
    changed_priority_option_vnd: 7_000_000, delta_vnd: -3_000_000,
  }],
  options: PLANNING_COMPARISON_PAYLOAD.options.map((option, index) => {
    const baseline = { minimum_balance_vnd: 18_000_000, minimum_balance_date: "2026-12-01", reserve_shortfall_vnd: 0 };
    const allocated = option.result.allocation["goal-1"];
    return {
      ...option,
      planning_output: {
        allocation_timing: "goal_deadline_lump_sum",
        goals: [{
          goal_id: "goal-1", name: "Quỹ dự phòng", deadline: "2027-09-01",
          target_vnd: 20_000_000, already_funded_vnd: 5_000_000,
          new_allocation_vnd: allocated, funded_at_deadline_vnd: 5_000_000 + allocated,
          remaining_gap_vnd: 15_000_000 - allocated,
        }],
        planned: {
          before_allocation: baseline,
          after_allocation: { ...baseline, minimum_balance_vnd: 16_000_000, minimum_balance_date: "2027-09-01" },
        },
        stress: {
          forecast_month_start: "2026-12-01", before_allocation: baseline,
          after_allocation: index === 0 ? baseline : { ...baseline, minimum_balance_vnd: 14_000_000, reserve_shortfall_vnd: 1_000_000 },
        },
        draft_eligible: index === 0,
      },
    };
  }),
};

describe("F04.4 ui.comparison table", () => {
  it("renders total fees, minimum balance and the reserve-violation warning for a cash vs installment comparison", () => {
    render(<ComparisonTable payload={PURCHASE_COMPARISON_PAYLOAD} />);
    const table = screen.getByRole("table", { name: /Bảng so sánh phương án/ });
    expect(table).toBeTruthy();
    expect(screen.getByText("Trả thẳng")).toBeTruthy();
    expect(screen.getByText("Trả góp")).toBeTruthy();
    // Cash: 0 fee, installment: 2,000,000 fee -- straight from each result.
    const rows = screen.getAllByRole("row");
    expect(rows[1].textContent).toContain("0 đ");
    expect(rows[1].textContent).toContain("Thiếu 13.000.000 đ");
    expect(rows[2].textContent).toContain("2.000.000 đ");
    expect(rows[2].textContent).toContain("Không");
    expect(table.textContent).not.toContain("/tools/");
    expect(screen.queryByText(/Compares scenarios/)).toBeNull();
  });

  it("renders unmet goals and infeasibility reason for an optimizer option, with '–' for its not-applicable fee column", () => {
    render(<ComparisonTable payload={OPTIMIZER_COMPARISON_PAYLOAD} />);
    expect(screen.getByText("Tối ưu phân bổ mục tiêu")).toBeTruthy();
    expect(screen.getByText(/demo emergency top-up: thiếu 20.000.000 đ/)).toBeTruthy();
    const rows = screen.getAllByRole("row");
    // Optimizer row: fee column not applicable.
    expect(rows[2].textContent).toContain("–");
    expect(rows[2].textContent).toContain("Dòng tiền dự kiến đã thấp hơn sàn dự phòng");
  });

  it("shows forecast provenance for a planning comparison without exposing internal scenario IDs", () => {
    render(<ComparisonTable payload={PLANNING_COMPARISON_PAYLOAD} />);
    const provenance = screen.getByRole("note", { name: "Nguồn dự báo" });
    expect(provenance.textContent).toContain("Dữ liệu dự báo là tổng hợp");
    expect(provenance.textContent).toContain("2026-10-31");
    expect(provenance.textContent).toContain("2026-08, 2026-09, 2026-10");
    expect(provenance.textContent).toContain("chưa được hiệu chỉnh bằng dữ liệu thực");
    expect(screen.queryByText("internal-scenario-a", { exact: false })).toBeNull();
  });

  it("renders after-allocation balance, goal outcomes and stress independently", () => {
    render(<ComparisonTable payload={VERIFIED_PLANNING_COMPARISON} />);
    expect(screen.getByText("Giữ ưu tiên hiện tại")).toBeTruthy();
    expect(screen.getByText("Đổi ưu tiên")).toBeTruthy();
    const changedRow = screen.getAllByRole("row")[2].textContent;
    expect(changedRow).toContain("16.000.000 đ ngày 2027-09-01");
    expect(changedRow).toContain("12.000.000 đ / 20.000.000 đ");
    expect(changedRow).toContain("Lịch dự kiến: đủ dự phòng");
    expect(changedRow).toContain("Kịch bản thận trọng: thiếu 1.000.000 đ ngày 2026-12-01");
    expect(changedRow).toContain("Chưa thể tạo bản nháp");
    expect(screen.getByText(/Quỹ dự phòng −3\.000\.000 đ/)).toBeTruthy();
  });

  it("rejects invalid planning comparison fields at the render boundary", () => {
    render(<ComparisonTable payload={{ ...VERIFIED_PLANNING_COMPARISON, allocation_deltas: [
      { ...VERIFIED_PLANNING_COMPARISON.allocation_deltas[0], delta_vnd: "3000000" },
    ] }} />);
    expect(screen.getByRole("alert")).toBeTruthy();
  });

  it("rejects planning comparison provenance outside the typed forecast shape", () => {
    render(
      <ComparisonTable
        payload={{
          ...PLANNING_COMPARISON_PAYLOAD,
          options: PLANNING_COMPARISON_PAYLOAD.options.map((option, index) =>
            index === 0
              ? { ...option, assumptions: { ...option.assumptions, forecast: { ...PLANNING_FORECAST, basis: "historical" } } }
              : option,
          ),
        }}
      />,
    );
    expect(screen.getByRole("alert").textContent).toContain("Không thể hiển thị kết quả so sánh");
  });

  it("rejects a payload shape that doesn't match CompareOptionsEventPayload", () => {
    render(<ComparisonTable payload={{ options: "not-an-array" }} />);
    expect(screen.getByRole("alert").textContent).toContain("Không thể hiển thị kết quả so sánh");
  });

  it("rejects a payload with fewer than 2 options", () => {
    render(<ComparisonTable payload={{ ...PURCHASE_COMPARISON_PAYLOAD, options: [PURCHASE_COMPARISON_PAYLOAD.options[0]] }} />);
    expect(screen.getByRole("alert").textContent).toContain("Không thể hiển thị kết quả so sánh");
  });
});
