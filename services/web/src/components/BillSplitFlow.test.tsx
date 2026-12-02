// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { api, ApiError } from "../api";
import type { Profile, Session } from "../api";
import BillSplitFlow from "./BillSplitFlow";

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const SESSION: Session = {
  session_id: "session-bill",
  snapshot_id: "snapshot-bill",
  version: 1,
  token: "private-bearer",
  ledger_variant: "expanded",
};

const PROFILE: Profile = {
  snapshot_id: "snapshot-bill",
  version: 1,
  as_of: "2026-11-28",
  balance_vnd: 35_000_000,
  reserve_vnd: 15_000_000,
  items: [],
  goals: [],
};

const SOURCE_ID = "01234567-89ab-4cde-8fab-0123456789ab";

function ok(body: unknown) {
  return { ok: true, status: 200, json: async () => body };
}

function eligible(version = 1, expenses = [{
  transaction_id: SOURCE_ID,
  transaction_date: "2026-11-20",
  category: "food",
  amount_vnd: 1200,
}]) {
  return { snapshot_id: PROFILE.snapshot_id, version, expenses };
}

function draft() {
  return {
    bill_draft_id: "bill-draft-1",
    status: "pending",
    base_snapshot_id: PROFILE.snapshot_id,
    base_version: 1,
    preview: {
      source_transaction_id: SOURCE_ID,
      source_transaction_date: "2026-11-20",
      source_category: "food",
      total_vnd: 1200,
      payer_participant_id: "person_an",
      payer_share_vnd: 600,
      receivable_vnd: 600,
      cash_movement_added: false,
      participants: [
        { participant_id: "person_an", share_vnd: 600 },
        { participant_id: "person_binh", share_vnd: 600 },
      ],
      items: [
        {
          item_id: "item_1",
          amount_vnd: 1200,
          shares: [
            { participant_id: "person_an", share_vnd: 600 },
            { participant_id: "person_binh", share_vnd: 600 },
          ],
        },
      ],
    },
  };
}

function receipt() {
  return {
    bill_draft_id: "bill-draft-1",
    status: "committed",
    version: 1,
    source_transaction_id: SOURCE_ID,
    receivable_id: "receivable-1",
    total_vnd: 1200,
    payer_share_vnd: 600,
    receivable_vnd: 600,
    cash_movement_added: false,
    participants: [
      { participant_id: "person_an", share_vnd: 600 },
      { participant_id: "person_binh", share_vnd: 600 },
    ],
    items: [],
    committed_at: "2026-11-30T00:00:00Z",
  };
}

it("reads a receipt only on request and lets the user correct the suggestions", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(ok(eligible())));
  const read = vi.spyOn(api, "readBillImage").mockResolvedValue({
    items: [{ name: "Phở", amount_vnd: 900 }, { name: "Trà", amount_vnd: null }], total_vnd: 1200,
  });
  const user = userEvent.setup();
  render(<BillSplitFlow token={SESSION.token} session={SESSION} profile={PROFILE} refetch={vi.fn()} />);
  const image = new File(["image"], "bill.png", { type: "image/png" });
  Object.defineProperty(image, "arrayBuffer", { value: async () => new ArrayBuffer(1) });
  await user.upload(screen.getByLabelText(/Ảnh hóa đơn/), image);
  expect(read).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Đọc ảnh hóa đơn" }));
  await screen.findByText(/Đã đọc 2 dòng/);
  expect((screen.getByRole("textbox", { name: "Tên món 1" }) as HTMLInputElement).value).toBe("Phở");
  expect((screen.getByRole("button", { name: "Xem trước phân bổ" }) as HTMLButtonElement).disabled).toBe(true);
  await user.selectOptions(await screen.findByRole("combobox", { name: "Khoản chi" }), SOURCE_ID);
  expect((screen.getByRole("textbox", { name: "Tên món 1" }) as HTMLInputElement).value).toBe("Phở");
  expect((screen.getByRole("textbox", { name: "Số tiền món 2" }) as HTMLInputElement).value).toBe("");
  await user.type(screen.getByRole("textbox", { name: "Số tiền món 2" }), "300");
  expect((screen.getByRole("textbox", { name: "Số tiền món 2" }) as HTMLInputElement).value).toBe("300");
});

it("shows a safe, actionable message when the vision provider rejects an image", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(ok(eligible())));
  vi.spyOn(api, "readBillImage").mockRejectedValue(new ApiError(502, "server_error", "error", "DeepSeek không chấp nhận ảnh. Hãy thử ảnh JPEG hoặc PNG rõ nét, dung lượng nhỏ hơn."));
  const user = userEvent.setup();
  render(<BillSplitFlow token={SESSION.token} session={SESSION} profile={PROFILE} refetch={vi.fn()} />);
  const image = new File(["image"], "bill.png", { type: "image/png" });
  Object.defineProperty(image, "arrayBuffer", { value: async () => new ArrayBuffer(1) });
  await user.upload(screen.getByLabelText(/Ảnh hóa đơn/), image);
  await user.click(screen.getByRole("button", { name: "Đọc ảnh hóa đơn" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Không đọc được ảnh này");
});

it("shows a friendly message when a vision error has no recognized detail", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(ok(eligible())));
  vi.spyOn(api, "readBillImage").mockRejectedValue(new ApiError(502, "server_error", "error", "unknown"));
  const user = userEvent.setup();
  render(<BillSplitFlow token={SESSION.token} session={SESSION} profile={PROFILE} refetch={vi.fn()} />);
  const image = new File(["image"], "bill.jpg", { type: "image/jpeg" });
  Object.defineProperty(image, "arrayBuffer", { value: async () => new ArrayBuffer(1) });
  await user.upload(screen.getByLabelText(/Ảnh hóa đơn/), image);
  await user.click(screen.getByRole("button", { name: "Đọc ảnh hóa đơn" }));
  expect((await screen.findByRole("alert")).textContent).toContain("tạm thời chưa khả dụng");
});

it("keeps a bill preview pending until an explicit click and retries uncertain confirms with the same key after a version change", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(ok(eligible()))
    .mockResolvedValueOnce(ok(draft()))
    .mockRejectedValueOnce(new TypeError("simulated lost response"))
    .mockResolvedValueOnce(ok(eligible(2, []))) // reload eligible sources after the version changes
    .mockResolvedValueOnce(ok(receipt()))
    .mockResolvedValueOnce(ok(eligible(2, [])));
  vi.stubGlobal("fetch", fetchMock);
  const user = userEvent.setup();
  const refetch = vi.fn();
  const first = render(<BillSplitFlow token={SESSION.token} session={SESSION} profile={PROFILE} refetch={refetch} />);

  await user.selectOptions(await screen.findByRole("combobox", { name: "Khoản chi" }), SOURCE_ID);
  await user.clear(screen.getByRole("textbox", { name: "Số tiền món 1" }));
  await user.type(screen.getByRole("textbox", { name: "Số tiền món 1" }), "1200");
  await user.click(screen.getByRole("button", { name: "Xem trước phân bổ" }));

  await screen.findByRole("heading", { name: "Xem trước phân bổ" });
  expect(screen.getAllByText("600 đ").length).toBeGreaterThan(1);
  expect(screen.getByText("1.200 đ")).toBeTruthy();
  expect(screen.getByText("An chịu")).toBeTruthy();
  expect(screen.queryByText(SOURCE_ID)).toBeNull();
  expect(fetchMock).toHaveBeenCalledTimes(2);

  await user.click(screen.getByRole("button", { name: "Xác nhận chia hóa đơn" }));
  expect(await screen.findByRole("alert")).toBeTruthy();
  const saved = JSON.parse(sessionStorage.getItem("fintwin.billDraft.session-bill") ?? "null") as {
    attempted: boolean;
    idempotencyKey: string;
  };
  expect(saved.attempted).toBe(true);
  expect(saved.idempotencyKey).toBeTruthy();

  first.rerender(
    <BillSplitFlow
      token={SESSION.token}
      session={SESSION}
      profile={{ ...PROFILE, version: 2 }}
      refetch={refetch}
    />,
  );
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
  expect(screen.getByRole("heading", { name: "Xem trước phân bổ" })).toBeTruthy();
  expect(screen.queryByText(/bản nháp .* cũ nên đã bị xóa/i)).toBeNull();
  await user.click(screen.getByRole("button", { name: "Thử xác nhận lại" }));

  await screen.findByRole("heading", { name: "Đã xác nhận chia hóa đơn" });
  expect(screen.getByText(/Phần An chịu: 600 đ/)).toBeTruthy();
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(6));
  const confirmCalls = fetchMock.mock.calls.filter(([url]) => String(url).includes("/bills/drafts/bill-draft-1/confirm"));
  expect(confirmCalls).toHaveLength(2);
  const firstHeaders = confirmCalls[0]?.[1]?.headers as Record<string, string>;
  const retryHeaders = confirmCalls[1]?.[1]?.headers as Record<string, string>;
  expect(firstHeaders["Idempotency-Key"]).toBe(saved.idempotencyKey);
  expect(retryHeaders["Idempotency-Key"]).toBe(saved.idempotencyKey);
  expect(refetch).not.toHaveBeenCalled(); // bill split does not change the profile snapshot/version
});

it("uses the selected demo persona as payer and limits the friend group to its four named members", async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce(ok(eligible()));
  vi.stubGlobal("fetch", fetchMock);
  const user = userEvent.setup();
  render(
    <BillSplitFlow
      token={SESSION.token}
      session={{ ...SESSION, profile_id: "variable_income" }}
      profile={PROFILE}
      refetch={vi.fn()}
    />,
  );

  expect(await screen.findByText(/Nhóm bạn Demo/)).toBeTruthy();
  await user.selectOptions(await screen.findByRole("combobox", { name: "Khoản chi" }), SOURCE_ID);
  const payer = screen.getByRole("combobox", { name: "Người thanh toán" }) as HTMLSelectElement;
  expect(payer.value).toBe("person_chi");
  expect([...payer.options].map((option) => option.textContent)).toEqual(["Chi", "An"]);

  await user.click(screen.getByRole("button", { name: "Thêm người" }));
  await user.click(screen.getByRole("button", { name: "Thêm người" }));

  expect(screen.getByText("Người tham gia: 4/4")).toBeTruthy();
  expect(screen.getByRole("checkbox", { name: "Dũng" })).toBeTruthy();
  expect((screen.getByRole("button", { name: "Thêm người" }) as HTMLButtonElement).disabled).toBe(true);
});

it("uses unique server-safe item IDs after an item is removed and another is added", async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce(ok(eligible())).mockResolvedValueOnce(ok(draft()));
  vi.stubGlobal("fetch", fetchMock);
  const user = userEvent.setup();
  render(<BillSplitFlow token={SESSION.token} session={SESSION} profile={PROFILE} refetch={vi.fn()} />);

  await user.selectOptions(await screen.findByRole("combobox", { name: "Khoản chi" }), SOURCE_ID);
  await user.click(screen.getByRole("button", { name: "Thêm món" }));
  await user.click(screen.getByRole("button", { name: "Thêm món" }));
  await user.click(screen.getByRole("button", { name: "Xóa món 2" }));
  await user.click(screen.getByRole("button", { name: "Thêm món" }));
  await user.type(screen.getByRole("textbox", { name: "Số tiền món 1" }), "400");
  await user.type(screen.getByRole("textbox", { name: "Số tiền món 2" }), "400");
  await user.type(screen.getByRole("textbox", { name: "Số tiền món 3" }), "400");
  await user.click(screen.getByRole("button", { name: "Xem trước phân bổ" }));

  await screen.findByRole("heading", { name: "Xem trước phân bổ" });
  const [draftUrl, draftCall] = fetchMock.mock.calls[1] as [string, RequestInit];
  expect(draftUrl).toContain("/bills/drafts");
  const body = JSON.parse(String(draftCall.body)) as { items: Array<{ item_id: string }> };
  expect(body.items.map((item) => item.item_id)).toEqual(["item_1", "item_3", "item_4"]);
  expect(new Set(body.items.map((item) => item.item_id)).size).toBe(3);
});
