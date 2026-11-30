// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.unstubAllGlobals();
});

const PROFILE_BODY = {
  snapshot_id: "snap1",
  version: 1,
  as_of: "2026-11-28",
  balance_vnd: 35_000_000,
  reserve_vnd: 15_000_000,
  items: [],
  goals: [],
};

const PLANS_BODY = { plans: [] };

it("offers a retry when the profile request fails, then shows the greeting", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    // First load attempt: GET /profile fails, GET /plans still fires (both
    // start before either settles) and succeeds on its own.
    .mockResolvedValueOnce({ ok: false, status: 503, headers: new Headers() })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY })
    // Retry: both succeed.
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY });
  vi.stubGlobal("fetch", fetchMock);
  const user = userEvent.setup();
  render(<App />);

  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Không đọc được hồ sơ");
  await user.click(screen.getByRole("button", { name: "Thử lại" }));

  await waitFor(() =>
    expect(screen.getByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?")).toBeTruthy(),
  );
  expect(fetchMock).toHaveBeenCalledTimes(5);
});

function agentReply(events: unknown[]) {
  return {
    turn_id: 1,
    assistant_text: "Tính đến 30/11/2026, bạn có thể chi an toàn tối đa 12.000.000 đ mà vẫn giữ quỹ dự phòng 15.000.000 đ.",
    speech_text: "Tính đến ngày 30 tháng 11, bạn có thể chi an toàn tối đa 12 triệu đồng.",
    events,
    awaiting: [],
    tools_called: ["get_financial_summary"],
  };
}

const CASHFLOW_EVENT = {
  schema_version: 1,
  session_id: "s1",
  turn_id: 1,
  tool_call_id: "tc1",
  snapshot_id: "snap1",
  type: "ui.cashflow",
  payload: {
    source: "financial_summary",
    snapshot_id: "snap1",
    reserve_vnd: 15_000_000,
    series: [{ date: "2026-11-28", balance_vnd: 35_000_000, reserve_gap_vnd: 20_000_000 }],
    summary: {
      as_of: "2026-11-28",
      balance_vnd: 35_000_000,
      available_vnd: 12_000_000,
      shortfall_vnd: 0,
      minimum_balance_vnd: 27_000_000,
    },
  },
};

async function startSession(fetchMock: ReturnType<typeof vi.fn>) {
  fetchMock
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY });
  vi.stubGlobal("fetch", fetchMock);
  const user = userEvent.setup();
  render(<App />);
  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");
  return user;
}

const NO_SERVER_VOICE = { ok: false, status: 503, headers: new Headers() };

it("a typed question is one conversation turn: the reply and the server's card are shown", async () => {
  const fetchMock = vi.fn();
  const user = await startSession(fetchMock);
  fetchMock
    .mockResolvedValueOnce({ ok: true, json: async () => agentReply([CASHFLOW_EVENT]) })
    .mockResolvedValueOnce(NO_SERVER_VOICE);

  await user.type(screen.getByLabelText("Nhập câu hỏi cho trợ lý"), "tôi còn chi được bao nhiêu{Enter}");

  await waitFor(() => expect(screen.getByText(/chi an toàn tối đa 12.000.000 đ/)).toBeTruthy());
  expect(screen.getByText("tôi còn chi được bao nhiêu")).toBeTruthy();
  const calls = fetchMock.mock.calls as Array<[string, RequestInit]>;
  const turn = calls.find(([url]) => url.includes("/agent/turns"));
  expect(turn?.[1]?.headers).toMatchObject({ Authorization: "Bearer secret" });
  expect(JSON.parse(String(turn?.[1]?.body))).toMatchObject({ input_text: "tôi còn chi được bao nhiêu" });
  // The card's figures come from the event payload, not from client math.
  await waitFor(() => expect(screen.getAllByText("27.000.000 đ").length).toBeGreaterThan(0));
});

it("ignores an event stamped for another snapshot", async () => {
  const fetchMock = vi.fn();
  const user = await startSession(fetchMock);
  const stale = { ...CASHFLOW_EVENT, snapshot_id: "old-snapshot" };
  fetchMock
    .mockResolvedValueOnce({ ok: true, json: async () => agentReply([stale]) })
    .mockResolvedValueOnce(NO_SERVER_VOICE);

  await user.type(screen.getByLabelText("Nhập câu hỏi cho trợ lý"), "tôi còn chi được bao nhiêu{Enter}");

  await waitFor(() => expect(screen.getByText(/chi an toàn tối đa 12.000.000 đ/)).toBeTruthy());
  expect(screen.queryByText("27.000.000 đ")).toBeNull();
});

it("a draft from the assistant waits for the confirm tap; nothing is confirmed by itself", async () => {
  const fetchMock = vi.fn();
  const user = await startSession(fetchMock);
  const draftEvent = {
    ...CASHFLOW_EVENT,
    tool_call_id: "tc2",
    type: "ui.draft",
    payload: {
      draft_id: "d1",
      status: "pending",
      base_snapshot_id: "snap1",
      base_version: 1,
      preview: {
        scenario_id: "sc1",
        scenario_kind: "purchase",
        assumptions: { payment_type: "cash", amount_vnd: 25_000_000 },
        note: "trả thẳng 25.000.000 đ",
        result: {
          payment_type: "cash",
          amount_vnd: 25_000_000,
          total_cost_vnd: 25_000_000,
          fees_vnd: 0,
          minimum_balance_vnd: 2_000_000,
          reserve_shortfall_vnd: 13_000_000,
          schedule: [],
          series: [],
          snapshot_id: "snap1",
        },
      },
    },
  };
  fetchMock
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ ...agentReply([draftEvent]), assistant_text: "Mình đã tạo bản nháp kế hoạch." }),
    })
    .mockResolvedValueOnce(NO_SERVER_VOICE);

  await user.type(screen.getByLabelText("Nhập câu hỏi cho trợ lý"), "lưu phương án này{Enter}");

  await screen.findByText("Mình đã tạo bản nháp kế hoạch.");
  expect(await screen.findByRole("button", { name: /Xác nhận/ })).toBeTruthy();
  const urls = (fetchMock.mock.calls as Array<[string]>).map(([url]) => url);
  expect(urls.some((url) => url.includes("/confirm"))).toBe(false);
});
