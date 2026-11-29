// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import CashflowPanel from "./CashflowPanel";

afterEach(() => cleanup());

// Mirrors the frozen contest fixture (tests/test_finance.py /
// tests/test_api.py): balance 35,000,000, reserve 15,000,000, horizon
// 2026-11-30 -> available 12,000,000 / shortfall 0.
const FINANCIAL_SUMMARY_PAYLOAD = {
  source: "financial_summary" as const,
  snapshot_id: "snap-1",
  horizon_date: "2026-11-30",
  reserve_vnd: 15_000_000,
  series: [
    { date: "2026-11-28", balance_vnd: 35_000_000, reserve_gap_vnd: 20_000_000 },
    { date: "2026-11-29", balance_vnd: 27_000_000, reserve_gap_vnd: 12_000_000 },
  ],
  summary: {
    as_of: "2026-11-30",
    balance_vnd: 35_000_000,
    available_vnd: 12_000_000,
    shortfall_vnd: 0,
    minimum_balance_vnd: 20_000_000,
  },
};

// Mirrors the frozen 25,000,000 cash-purchase fixture: minimum_balance_vnd
// 2,000,000, reserve_shortfall_vnd 13,000,000 (2,000,000 - 15,000,000).
const SCENARIO_PAYLOAD = {
  source: "simulate_purchase" as const,
  snapshot_id: "snap-1",
  reserve_vnd: 15_000_000,
  series: [{ date: "2026-11-28", balance_vnd: 10_000_000, reserve_gap_vnd: -5_000_000 }],
  scenario: {
    payment_type: "cash",
    amount_vnd: 25_000_000,
    total_cost_vnd: 25_000_000,
    fees_vnd: 0,
    minimum_balance_vnd: 2_000_000,
    reserve_shortfall_vnd: 13_000_000,
  },
};

describe("F04.2/F04.3 ui.cashflow panel", () => {
  it("renders the financial-summary card with the server's own VND-formatted numbers, never recomputed", () => {
    const { container } = render(<CashflowPanel payload={FINANCIAL_SUMMARY_PAYLOAD} />);
    // Scope to the summary card's own metric values (the chart/table below
    // repeats some of these same numbers in a different row, by design).
    const metricValues = Array.from(container.querySelectorAll(".metrics strong")).map((el) => el.textContent);
    expect(metricValues).toEqual(["35.000.000 đ", "15.000.000 đ", "12.000.000 đ", "20.000.000 đ"]);
    // The requested horizon is after the last series event; show the
    // explicit tool horizon instead of pretending the series ends there.
    expect(screen.getByText("Tổng quan tài chính đến 2026-11-30")).toBeTruthy();
    expect(screen.getByText("2026-11-29")).toBeTruthy();
    // No shortfall warning when shortfall_vnd is 0.
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("renders the accessible data-table fallback alongside the chart with the same snapshot's rows", () => {
    render(<CashflowPanel payload={FINANCIAL_SUMMARY_PAYLOAD} />);
    const table = screen.getByRole("table", { name: /Bảng số liệu/ });
    expect(table).toBeTruthy();
    expect(screen.getByText("2026-11-28")).toBeTruthy();
    expect(screen.getByText("2026-11-29")).toBeTruthy();
    // The chart itself is present as an accessible image region alongside the table.
    expect(screen.getByRole("img", { name: /Biểu đồ số dư/ })).toBeTruthy();
  });

  it("renders the scenario card's reserve_shortfall_vnd warning for the 25,000,000 cash-purchase fixture", () => {
    const { container } = render(<CashflowPanel payload={SCENARIO_PAYLOAD} />);
    const metricValues = Array.from(container.querySelectorAll(".metrics strong")).map((el) => el.textContent);
    // amount_vnd and total_cost_vnd are both 25,000,000 for a cash purchase (no fee).
    expect(metricValues).toEqual(["25.000.000 đ", "25.000.000 đ", "0 đ", "2.000.000 đ"]);
    expect(screen.getByRole("alert").textContent).toContain("13.000.000 đ");
  });

  it("rejects a payload shape that doesn't match CashflowEventPayload", () => {
    render(<CashflowPanel payload={{ series: "not-an-array" }} />);
    expect(screen.getByRole("alert").textContent).toContain("không hợp lệ");
  });
});
