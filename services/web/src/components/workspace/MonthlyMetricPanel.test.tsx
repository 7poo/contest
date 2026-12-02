// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Profile, Session } from "../../api";
import MonthlyMetricPanel from "./MonthlyMetricPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const session: Session = {
  session_id: "session-metric",
  snapshot_id: "snapshot-metric",
  version: 1,
  token: "private-bearer",
  history_start: "2025-11-29",
  history_end: "2026-11-27",
};

const profile: Profile = {
  snapshot_id: session.snapshot_id,
  version: 1,
  as_of: "2026-11-28",
  balance_vnd: 35_000_000,
  reserve_vnd: 15_000_000,
  items: [],
  goals: [],
};

function result(metric: "total_income" | "actual_expense", values: number[]) {
  const groups = values.map((value, index) => ({ key: index === 0 ? "2026-10" : "2026-11", value }));
  return {
    session_id: session.session_id,
    snapshot_id: session.snapshot_id,
    metric,
    metric_version: "v2",
    value: values.reduce((sum, value) => sum + value, 0),
    unit: "vnd",
    period: `${session.history_start}:${session.history_end}`,
    period_start: session.history_start,
    period_end: session.history_end,
    filters: {},
    compare_period: null,
    compare_value: null,
    delta: null,
    source: "ledger",
    basis: "synthetic",
    seed_version: "demo-ledger-expanded-v1",
    history_scope: "seed_plus_confirmed_reconciliation",
    group_by: "month",
    groups,
  };
}

it("requests typed server metrics for the authenticated ledger and renders signed monthly expense values", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({ ok: true, status: 200, json: async () => result("total_income", [1000, 500]) })
    .mockResolvedValueOnce({ ok: true, status: 200, json: async () => result("actual_expense", [700, -50]) });
  vi.stubGlobal("fetch", fetchMock);
  const user = userEvent.setup();
  render(<MonthlyMetricPanel session={session} profile={profile} token={session.token} refetch={vi.fn()} />);

  await user.click(screen.getByText("Xu hướng thu chi theo tháng"));
  await user.click(screen.getByRole("button", { name: "Xem thu chi 12 tháng" }));

  expect(await screen.findByText("1.000 đ")).toBeTruthy();
  expect(screen.getAllByText("Chi cá nhân").length).toBeGreaterThan(0);
  expect(screen.getByText("-50 đ")).toBeTruthy();
  expect(screen.getByText(/Dữ liệu giả lập/)).toBeTruthy();
  expect(screen.queryByText(/demo-ledger-expanded-v1/)).toBeNull();
  expect(fetchMock).toHaveBeenCalledTimes(2);
  const requestBodies = fetchMock.mock.calls.map(([, init]) => JSON.parse(String((init as RequestInit).body)) as Record<string, unknown>);
  expect(requestBodies).toEqual([
    {
      metric: "total_income",
      source: "ledger",
      period: "2025-11-29:2026-11-27",
      group_by: "month",
      metric_version: "v2",
    },
    {
      metric: "actual_expense",
      source: "ledger",
      period: "2025-11-29:2026-11-27",
      group_by: "month",
      metric_version: "v2",
    },
  ]);
  expect(JSON.stringify(requestBodies)).not.toContain("session_id");
});
