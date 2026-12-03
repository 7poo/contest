// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.unstubAllGlobals();
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: undefined });
});

/**
 * jsdom has no real microphone; these stand in for the browser's own
 * getUserMedia outcome so the mic-button wiring (F07) can be exercised
 * under each real permission state. "unavailable" is in fact jsdom's
 * untouched default (no MediaDevices implementation at all).
 */
function stubMicPermission(outcome: "granted" | "denied" | "unavailable") {
  if (outcome === "unavailable") {
    Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: undefined });
    return;
  }
  const getUserMedia =
    outcome === "granted"
      ? vi.fn().mockResolvedValue({ getTracks: () => [] })
      : vi.fn().mockRejectedValue(new DOMException("Permission denied", "NotAllowedError"));
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia } });
}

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

it("shows the image failure reason and keeps the file and question for a successful retry", async () => {
  let uploads = 0;
  const fetchMock = vi.fn(async (url: string) => {
    if (url.endsWith("/demo/session")) return { ok: true, json: async () => ({ session_id: "s1", token: "secret", snapshot_id: "snap1", version: 1 }) };
    if (url.endsWith("/profile")) return { ok: true, json: async () => PROFILE_BODY };
    if (url.endsWith("/plans")) return { ok: true, json: async () => PLANS_BODY };
    if (url.includes("/image?snapshot_id=")) {
      uploads++;
      if (uploads === 1) return new Response(JSON.stringify({ detail: "Máy chủ không kết nối được DeepSeek. Hãy thử lại." }), { status: 502 });
      return { ok: true, json: async () => ({ attachment_id: "image1", text: "Ảnh thử" }) };
    }
    if (url.endsWith("/turns")) return { ok: true, json: async () => ({ schema_version: 1, session_id: "s1", snapshot_id: "snap1", turn_id: 1, assistant_text: "Mình đã đọc được nội dung ảnh.", events: [] }) };
    throw new Error("Unexpected path");
  });
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);
  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByRole("button", { name: "Thêm ảnh" });
  const image = new File(["image"], "anh.png", { type: "image/png" });
  Object.defineProperty(image, "arrayBuffer", { value: async () => new ArrayBuffer(5) });
  await user.upload(screen.getByLabelText("Chọn ảnh cho cuộc trò chuyện"), image);
  await user.type(screen.getByRole("textbox"), "Đọc ảnh giúp tôi");
  await user.click(screen.getByRole("button", { name: "Gửi" }));
  expect(await screen.findByText(/Chưa đọc được ảnh: Máy chủ không kết nối được DeepSeek/)).toBeTruthy();
  expect(screen.getByText("anh.png")).toBeTruthy();
  expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toBe("Đọc ảnh giúp tôi");
  await user.click(screen.getByRole("button", { name: "Gửi" }));
  expect(await screen.findByText("Mình đã đọc được nội dung ảnh.")).toBeTruthy();
  expect(screen.queryByText("anh.png")).toBeNull();
});

function stubConversationFetch(fetchMock: ReturnType<typeof vi.fn>) {
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    if (url.endsWith("/conversations") && (!init?.method || init.method === "GET")) {
      return Promise.resolve({ ok: true, json: async () => ({ conversations: [] }) });
    }
    if (url.endsWith("/conversations") && init?.method === "POST") {
      return Promise.resolve({ ok: true, json: async () => ({ id: "chat1", messages: [] }) });
    }
    return (fetchMock as unknown as typeof fetch)(url, init);
  });
}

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
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);

  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Không tải được dữ liệu phiên");
  await user.click(screen.getByRole("button", { name: "Thử lại" }));

  await waitFor(() =>
    expect(screen.getByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?")).toBeTruthy(),
  );
  expect(fetchMock).toHaveBeenCalledTimes(5);
});

it("creates a session from the selected synthetic person's financial profile", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        session_id: "s-chi",
        snapshot_id: "snap-chi",
        version: 1,
        token: "secret",
        profile_id: "variable_income",
        ledger_variant: "classic",
      }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY });
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);

  await user.selectOptions(screen.getByRole("combobox", { name: "Nhân vật demo" }), "variable_income");
  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");

  const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
  expect(url).toContain("/demo/session");
  expect(JSON.parse(String(init.body))).toEqual({
    profile_id: "variable_income",
    ledger_variant: "classic",
  });
});

it("keeps raw profile editing, ledger history, and QA controls off the active workspace", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY });
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);

  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");

  expect(screen.queryByRole("heading", { name: /Hồ sơ của bạn|Lịch sử thu chi mô phỏng/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /Sửa hồ sơ|Đổi bộ dữ liệu demo|Thử nghiệm trực tiếp|Mô phỏng mua|Thử scenario/ })).toBeNull();
  expect(screen.queryByText(/seed_version|ledger_transactions|snapshot_id/i)).toBeNull();
  expect(screen.queryByText("Dữ liệu demo")).toBeNull();
});

it("selects a utility from the sheet and displays its output in chat", async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }) })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY });
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);
  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");
  await user.click(screen.getByRole("button", { name: "Mở tiện ích" }));
  const dialog = screen.getByRole("dialog", { name: "Lịch sử hoạt động" });
  expect(dialog.textContent).toContain("Thu chi");
  expect(dialog.textContent).not.toContain("Xu hướng thu chi theo tháng");
  await user.click(screen.getByRole("button", { name: "Thu chi" }));
  expect(screen.queryByRole("dialog", { name: "Lịch sử hoạt động" })).toBeNull();
  expect(screen.getByText("Xu hướng thu chi theo tháng")).toBeTruthy();
});

it("routes a question through the conversation and renders only the server text and accepted workspace event", async () => {
  const agentTurnBody = {
    schema_version: 1,
    session_id: "s1",
    turn_id: 1,
    snapshot_id: "snap1",
    assistant_text: "Theo hồ sơ hiện tại, bạn có thể chi an toàn 12.000.000 đ.",
    events: [
      {
        schema_version: 1,
        session_id: "s1",
        turn_id: 1,
        tool_call_id: "tool1",
        snapshot_id: "snap1",
        type: "ui.cashflow",
        payload: {
          source: "financial_summary",
          snapshot_id: "snap1",
          horizon_date: "2026-12-28",
          reserve_vnd: 15_000_000,
          series: [{ date: "2026-12-27", balance_vnd: 20_000_000, reserve_gap_vnd: 5_000_000 }],
          summary: {
            as_of: "2026-11-28",
            balance_vnd: 35_000_000,
            available_vnd: 12_000_000,
            shortfall_vnd: 0,
            minimum_balance_vnd: 20_000_000,
          },
        },
      },
    ],
  };
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => agentTurnBody });
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);

  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");

  await user.type(screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }), "Mức chi an toàn đến ngày 2026-12-28.");
  await user.click(screen.getByRole("button", { name: "Gửi" }));

  expect(await screen.findByText(agentTurnBody.assistant_text)).toBeTruthy();
  await waitFor(() => expect(screen.getByText("12.000.000 đ")).toBeTruthy());
  expect(screen.getByText("Tổng quan tài chính đến 2026-12-28")).toBeTruthy();
  expect(screen.getByText("35.000.000 đ")).toBeTruthy();
  expect(screen.getByText("15.000.000 đ")).toBeTruthy();

  const [, , , safeSpendCall] = fetchMock.mock.calls as Array<[string, RequestInit]>;
  expect(safeSpendCall[0]).toContain("/conversations/chat1/turns");
  expect(safeSpendCall[1]?.headers).toMatchObject({ Authorization: "Bearer secret" });
  const safeSpendBody = JSON.parse(String(safeSpendCall[1]?.body));
  expect(safeSpendBody).toMatchObject({
    input_text: "Mức chi an toàn đến ngày 2026-12-28.",
    snapshot_id: "snap1",
  });
  expect(safeSpendBody.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
});

it("keeps a current comparison through a side read and hides it after a stale-workflow conflict", async () => {
  const workflow = (status: "collecting" | "comparison_ready") => ({
    status,
    snapshot_id: "snap1",
    base_version: 1,
    missing_fields: [],
    available_goals: [],
    selected_goal_id: null,
    horizon_date: status === "collecting" ? null : "2027-10-01",
    forecast: null,
    scenario_ids: status === "collecting" ? [] : ["scenario-a", "scenario-b"],
    draft_id: null,
  });
  const planningEvent = {
    schema_version: 1,
    session_id: "s1",
    turn_id: 2,
    tool_call_id: "comparison-2",
    snapshot_id: "snap1",
    type: "ui.comparison",
    payload: {
      snapshot_id: "snap1",
      horizon_date: "2027-10-01",
      assumptions_note: "Two options from this workflow.",
      workflow_id: "workflow-1",
      workflow_revision: 2,
      options: ["scenario-a", "scenario-b"].map((scenarioId) => ({
        scenario_id: scenarioId,
        assumptions: { horizon_date: "2027-10-01", goal_ids: ["goal-1"] },
        created_at: "2026-11-28T00:00:00Z",
        result: {
          feasible: true,
          reason: null,
          reserve_vnd: 15_000_000,
          minimum_balance_vnd: 18_000_000,
          allocation: { "goal-1": 10_000_000 },
          unmet_goals: [],
        },
      })),
    },
  };
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY })
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        schema_version: 1,
        session_id: "s1",
        turn_id: 1,
        snapshot_id: "snap1",
        assistant_text: "Mình sẽ giúp bạn lập kế hoạch.",
        workflow_id: "workflow-1",
        workflow_revision: 1,
        workflow: workflow("collecting"),
        events: [],
      }),
    })
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        schema_version: 1,
        session_id: "s1",
        turn_id: 2,
        snapshot_id: "snap1",
        assistant_text: "Đây là hai phương án.",
        workflow_id: "workflow-1",
        workflow_revision: 2,
        workflow: workflow("comparison_ready"),
        events: [planningEvent],
      }),
    })
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        schema_version: 1,
        session_id: "s1",
        turn_id: 3,
        snapshot_id: "snap1",
        assistant_text: "Kết quả tra cứu đã sẵn sàng.",
        workflow_id: null,
        workflow_revision: null,
        workflow: null,
        events: [],
      }),
    })
    .mockResolvedValueOnce({
      ok: false,
      status: 409,
      headers: new Headers(),
      clone: () => ({ json: async () => ({ detail: "workflow revision changed" }) }),
    });
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);

  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");
  const input = screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" });
  await user.type(input, "Lập kế hoạch tài chính của tôi");
  await user.click(screen.getByRole("button", { name: "Gửi" }));
  await screen.findByText("Mình sẽ giúp bạn lập kế hoạch.");

  await user.type(input, "Ưu tiên mục tiêu Emergency fund, đến ngày 2027-10-01");
  await user.click(screen.getByRole("button", { name: "Gửi" }));
  expect(await screen.findByRole("heading", { name: "So sánh phương án đến 2027-10-01" })).toBeTruthy();

  await user.type(input, "Tra cứu: Tổng chi tháng 10/2026");
  await user.click(screen.getByRole("button", { name: "Gửi" }));
  expect(await screen.findByText("Kết quả tra cứu đã sẵn sàng.")).toBeTruthy();
  expect(screen.getByRole("heading", { name: "So sánh phương án đến 2027-10-01" })).toBeTruthy();
  const sideReadBody = JSON.parse(String(fetchMock.mock.calls[5]?.[1]?.body));
  expect(sideReadBody).toMatchObject({ workflow_id: "workflow-1", workflow_revision: 2 });
  expect(sideReadBody.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);

  await user.type(input, "Tạo bản nháp phương án 1");
  await user.click(screen.getByRole("button", { name: "Gửi" }));
  expect(await screen.findByText("Hồ sơ đã thay đổi. Hãy tải lại dữ liệu rồi hỏi lại.")).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "So sánh phương án đến 2027-10-01" })).toBeNull();
  expect(JSON.parse(sessionStorage.getItem("fintwin.agent.workflow") ?? "null")).toMatchObject({
    workflow_id: "workflow-1",
    workflow_revision: 2,
  });
});

it("lets a new text turn interrupt a slow request and ignores the old response when it arrives late", async () => {
  let resolveFirst!: (value: unknown) => void;
  const firstRequest = new Promise<unknown>((resolve) => {
    resolveFirst = resolve;
  });
  const response = (turnId: number, assistantText: string) => ({
    ok: true,
    json: async () => ({
      schema_version: 1,
      session_id: "s1",
      turn_id: turnId,
      snapshot_id: "snap1",
      assistant_text: assistantText,
      events: [],
    }),
  });
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY })
    .mockImplementationOnce(() => firstRequest)
    .mockResolvedValueOnce(response(2, "Đây là câu trả lời mới."));
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);

  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");
  await user.type(screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }), "Mức chi an toàn đến ngày 2026-12-28.");
  await user.click(screen.getByRole("button", { name: "Gửi" }));
  const input = screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" });
  await user.type(input, "Mình muốn hỏi lại");
  await user.click(screen.getByRole("button", { name: "Ngắt và gửi" }));

  expect(await screen.findByText("Đây là câu trả lời mới.")).toBeTruthy();
  await act(async () => {
    resolveFirst(response(1, "Đây là câu trả lời cũ."));
  });
  expect(screen.queryByText("Đây là câu trả lời cũ.")).toBeNull();
  expect(screen.getByText("Đây là câu trả lời mới.")).toBeTruthy();
  expect(fetchMock.mock.calls[3]?.[1]?.signal?.aborted).toBe(true);
});

it("does not display assistant text or components from a malformed response envelope", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY })
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        schema_version: 1,
        session_id: "another-session",
        turn_id: 1,
        snapshot_id: "snap1",
        assistant_text: "Phản hồi sai phiên.",
        events: [],
      }),
    });
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);

  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");
  await user.type(screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }), "Mức chi an toàn đến ngày 2026-12-28.");
  await user.click(screen.getByRole("button", { name: "Gửi" }));

  expect(await screen.findByText("Không nhận được phản hồi hợp lệ từ trợ lý. Hãy thử lại.")).toBeTruthy();
  expect(screen.queryByText("Phản hồi sai phiên.")).toBeNull();
});

it("shows an agent-created draft preview and waits for an explicit idempotent confirmation click", async () => {
  const draftResponse = {
    draft_id: "agent-draft1",
    status: "pending",
    base_snapshot_id: "snap1",
    base_version: 1,
    preview: {
      scenario_id: "scenario1",
      scenario_kind: "purchase",
      assumptions: { amount_vnd: 25_000_000, payment_type: "cash", purchase_date: "2026-11-28", horizon_date: "2027-11-28" },
      result: {
        snapshot_id: "snap1",
        payment_type: "cash",
        amount_vnd: 25_000_000,
        total_cost_vnd: 25_000_000,
        fees_vnd: 0,
        minimum_balance_vnd: 10_000_000,
        reserve_shortfall_vnd: 5_000_000,
        schedule: [{ date: "2026-11-28", amount_vnd: 25_000_000 }],
        series: [{ date: "2026-11-28", balance_vnd: 10_000_000, reserve_gap_vnd: -5_000_000 }],
      },
      note: "",
    },
  };
  const receipt = {
    plan_id: "plan1",
    draft_id: "agent-draft1",
    status: "committed",
    version: 2,
    committed_at: "2026-11-28T00:00:00Z",
  };
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY })
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        schema_version: 1,
        session_id: "s1",
        turn_id: 1,
        snapshot_id: "snap1",
        assistant_text: "Mình đã chuẩn bị bản nháp để bạn xem và xác nhận.",
        events: [
          {
            schema_version: 1,
            session_id: "s1",
            turn_id: 1,
            tool_call_id: "tool-draft1",
            snapshot_id: "snap1",
            type: "ui.draft",
            payload: draftResponse,
          },
        ],
      }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => receipt })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY });
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);

  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");
  await user.type(screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }), "Tạo bản nháp mua laptop 25 triệu");
  await user.click(screen.getByRole("button", { name: "Gửi" }));

  expect(await screen.findByText(/Xem trước kế hoạch/)).toBeTruthy();
  expect(screen.getByText("Mình đã chuẩn bị bản nháp để bạn xem và xác nhận.")).toBeTruthy();
  expect(fetchMock).toHaveBeenCalledTimes(4);
  const storedDraft = JSON.parse(sessionStorage.getItem("fintwin.planDraft") ?? "null") as { idempotencyKey: string };
  expect(storedDraft.idempotencyKey).toBeTruthy();

  await user.click(screen.getByRole("button", { name: "Xác nhận lưu kế hoạch" }));
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(7));
  expect(screen.getByRole("heading", { name: "Kế hoạch đã được lưu" })).toBeTruthy();
  expect(screen.getByText(/Xác nhận thành công/)).toBeTruthy();
  const [confirmUrl, confirmCall] = fetchMock.mock.calls[4] as [string, RequestInit];
  expect(confirmUrl).toContain("/plans/agent-draft1/confirm");
  expect(confirmCall.headers).toMatchObject({ "Idempotency-Key": storedDraft.idempotencyKey });
});

it("keeps the confirmation receipt visible while the committed plan refetch is in flight", async () => {
  const draftResponse = {
    draft_id: "agent-draft-refetch",
    status: "pending",
    base_snapshot_id: "snap1",
    base_version: 1,
    preview: {
      scenario_id: "scenario-refetch",
      scenario_kind: "purchase",
      assumptions: { amount_vnd: 25_000_000, payment_type: "cash", purchase_date: "2026-11-28", horizon_date: "2027-11-28" },
      result: {
        snapshot_id: "snap1",
        payment_type: "cash",
        amount_vnd: 25_000_000,
        total_cost_vnd: 25_000_000,
        fees_vnd: 0,
        minimum_balance_vnd: 10_000_000,
        reserve_shortfall_vnd: 5_000_000,
        schedule: [{ date: "2026-11-28", amount_vnd: 25_000_000 }],
        series: [{ date: "2026-11-28", balance_vnd: 10_000_000, reserve_gap_vnd: -5_000_000 }],
      },
      note: "",
    },
  };
  const receipt = {
    plan_id: "plan-refetch",
    draft_id: "agent-draft-refetch",
    status: "committed",
    version: 2,
    committed_at: "2026-11-28T00:00:00Z",
  };
  let resolveProfileRefresh!: (value: unknown) => void;
  let resolvePlansRefresh!: (value: unknown) => void;
  const profileRefreshStarted = new Promise<unknown>((resolve) => {
    resolveProfileRefresh = resolve;
  });
  const plansRefreshStarted = new Promise<unknown>((resolve) => {
    resolvePlansRefresh = resolve;
  });
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY })
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        schema_version: 1,
        session_id: "s1",
        turn_id: 1,
        snapshot_id: "snap1",
        assistant_text: "Đã chuẩn bị bản nháp.",
        events: [
          {
            schema_version: 1,
            session_id: "s1",
            turn_id: 1,
            tool_call_id: "tool-refetch",
            snapshot_id: "snap1",
            type: "ui.draft",
            payload: draftResponse,
          },
        ],
      }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => receipt })
    .mockImplementationOnce(() => profileRefreshStarted)
    .mockImplementationOnce(() => plansRefreshStarted);
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);

  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");
  await user.type(screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }), "Tạo bản nháp mua laptop");
  await user.click(screen.getByRole("button", { name: "Gửi" }));
  await screen.findByRole("heading", { name: /Xem trước kế hoạch/ });

  await user.click(screen.getByRole("button", { name: "Xác nhận lưu kế hoạch" }));
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(7));
  expect(screen.getByRole("heading", { name: "Kế hoạch đã được lưu" })).toBeTruthy();
  expect(screen.getByText(/Xác nhận thành công/)).toBeTruthy();

  await act(async () => {
    resolveProfileRefresh({ ok: true, json: async () => PROFILE_BODY });
    resolvePlansRefresh({ ok: true, json: async () => PLANS_BODY });
  });
  await waitFor(() => expect(screen.getByText("Kế hoạch đã lưu")).toBeTruthy());
  expect(screen.getByRole("heading", { name: "Kế hoạch đã được lưu" })).toBeTruthy();
  expect(screen.getByText(/Xác nhận thành công/)).toBeTruthy();
});

/**
 * F07 mic-button wiring: pressing mic must not silently request+discard
 * permission any more. It must route through `selectVoiceAdapter()`'s real
 * decision and — since there is no real provider in this environment —
 * actually deliver whatever text was typed through the same `/agent/turns`
 * gateway and event reducer as the "Gửi" button, with an honest fallback
 * notice. These three cases cover every fallback reason that has a real
 * code path today per selectAdapter.ts/docs/codemap.md (mic denied, mic
 * unavailable, and — even with mic granted — no provider configured).
 */
const agentTurnBodyFor = (text: string) => ({
  schema_version: 1,
  session_id: "s1",
  turn_id: 1,
  snapshot_id: "snap1",
  assistant_text: `Đã nhận: ${text}`,
  events: [],
});

async function renderReadySession(fetchMock: ReturnType<typeof vi.fn>) {
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);
  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");
  return user;
}

it("mic press with mic permission denied falls back to text and still produces a real turn", async () => {
  stubMicPermission("denied");
  const typed = "Mức chi an toàn 30 ngày tới?";
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => agentTurnBodyFor(typed) });
  const user = await renderReadySession(fetchMock);

  await user.type(screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }), typed);
  await user.click(screen.getByRole("button", { name: "Bắt đầu nói" }));

  expect(await screen.findByText(agentTurnBodyFor(typed).assistant_text)).toBeTruthy();
  expect(screen.getByRole("status").textContent).toContain(
    "Trình duyệt từ chối quyền dùng mic — hãy nhập câu hỏi để tiếp tục bằng văn bản.",
  );
  const turnCall = fetchMock.mock.calls[3] as [string, RequestInit];
  expect(turnCall[0]).toContain("/agent/turns");
  const body = JSON.parse(String(turnCall[1]?.body));
  expect(body).toMatchObject({ input_text: typed, snapshot_id: "snap1" });
  expect(body.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
  expect((screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }) as HTMLInputElement).value).toBe("");
});

it("mic press with no mic support on this device falls back to text and still produces a real turn", async () => {
  stubMicPermission("unavailable");
  const typed = "An toàn trong 3 tháng tới?";
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => agentTurnBodyFor(typed) });
  const user = await renderReadySession(fetchMock);

  await user.type(screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }), typed);
  await user.click(screen.getByRole("button", { name: "Bắt đầu nói" }));

  expect(await screen.findByText(agentTurnBodyFor(typed).assistant_text)).toBeTruthy();
  expect(screen.getByRole("status").textContent).toContain(
    "Thiết bị này không hỗ trợ mic — hãy nhập câu hỏi để tiếp tục bằng văn bản.",
  );
  const turnCall = fetchMock.mock.calls[3] as [string, RequestInit];
  expect(turnCall[0]).toContain("/agent/turns");
  const body = JSON.parse(String(turnCall[1]?.body));
  expect(body).toMatchObject({ input_text: typed, snapshot_id: "snap1" });
  expect(body.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
});

it("mic press with mic permission granted still falls back to text (no provider configured) and still produces a real turn", async () => {
  stubMicPermission("granted");
  const typed = "Mức chi an toàn đến hết năm sau?";
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => agentTurnBodyFor(typed) });
  const user = await renderReadySession(fetchMock);

  await user.type(screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }), typed);
  await user.click(screen.getByRole("button", { name: "Bắt đầu nói" }));

  // tapMic() genuinely holds the (stubbed) open mic stream for ~900ms before
  // selectVoiceAdapter() even runs — that part of the mic UX is real and
  // predates this change; this test just needs a long enough window.
  expect(await screen.findByText(agentTurnBodyFor(typed).assistant_text, {}, { timeout: 3000 })).toBeTruthy();
  expect(screen.getByRole("status").textContent).toContain(
    "Giọng nói chưa được cấu hình trong bản demo này — hãy nhập câu hỏi để tiếp tục bằng văn bản.",
  );
  const turnCall = fetchMock.mock.calls[3] as [string, RequestInit];
  expect(turnCall[0]).toContain("/agent/turns");
  const body = JSON.parse(String(turnCall[1]?.body));
  expect(body).toMatchObject({ input_text: typed, snapshot_id: "snap1" });
  expect(body.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
}, 10000);

it("mic press with nothing typed reports the honest fallback reason but sends no turn", async () => {
  stubMicPermission("unavailable");
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY });
  const user = await renderReadySession(fetchMock);

  await user.click(screen.getByRole("button", { name: "Bắt đầu nói" }));

  await waitFor(() =>
    expect(screen.getByRole("status").textContent).toContain(
      "Thiết bị này không hỗ trợ mic — hãy nhập câu hỏi để tiếp tục bằng văn bản.",
    ),
  );
  expect(fetchMock).toHaveBeenCalledTimes(3);
});

it("shows bill splitting in a classic session and opens the image flow after creating an expanded session", async () => {
  const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
    if (url.endsWith("/demo/session")) {
      const body = JSON.parse(String(options?.body));
      return { ok: true, json: async () => ({ session_id: body.ledger_variant, snapshot_id: "snap1", version: 1, token: "secret", ledger_variant: body.ledger_variant }) };
    }
    if (url.endsWith("/profile")) return { ok: true, json: async () => PROFILE_BODY };
    if (url.endsWith("/plans")) return { ok: true, json: async () => PLANS_BODY };
    return { ok: true, json: async () => ({ snapshot_id: "snap1", version: 1, expenses: [] }) };
  });
  stubConversationFetch(fetchMock);
  const user = userEvent.setup();
  render(<App />);
  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByRole("button", { name: "Mở tiện ích" });
  await user.type(screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }), "Câu hỏi đang viết");
  await user.click(screen.getByRole("button", { name: "Mở tiện ích" }));
  await user.click(screen.getByRole("button", { name: "Chia hóa đơn" }));
  expect(screen.queryByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" })).toBeNull();
  expect(screen.getByText(/chuyển khỏi cuộc trò chuyện hiện tại/)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: /Trở lại trò chuyện/ }));
  expect((screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }) as HTMLTextAreaElement).value).toBe("Câu hỏi đang viết");
  await user.click(screen.getByRole("button", { name: "Mở tiện ích" }));
  await user.click(screen.getByRole("button", { name: "Chia hóa đơn" }));
  await user.click(screen.getByRole("button", { name: "Tạo phiên demo chia hóa đơn" }));
  const imageInput = await screen.findByLabelText(/Ảnh hóa đơn/);
  expect((imageInput as HTMLInputElement).disabled).toBe(false);
});
