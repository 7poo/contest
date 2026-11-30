// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Profile, Session } from "../api";
import ReconciliationFlow from "./ReconciliationFlow";

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.unstubAllGlobals();
});

const SESSION: Session = {
  session_id: "session-reconcile",
  snapshot_id: "snapshot-reconcile",
  version: 1,
  token: "private-bearer",
  profile_id: "standard",
  ledger_variant: "classic",
  history_start: "2025-11-29",
  history_end: "2026-11-27",
};

const PROFILE: Profile = {
  snapshot_id: SESSION.snapshot_id,
  version: 1,
  as_of: "2026-11-28",
  balance_vnd: 35_000_000,
  reserve_vnd: 15_000_000,
  items: [],
  goals: [],
};

function ok(body: unknown) {
  return { ok: true, status: 200, json: async () => body };
}

function draft() {
  return {
    draft_id: "reconciliation-draft-1",
    status: "pending",
    base_snapshot_id: SESSION.snapshot_id,
    base_version: 1,
    preview: {
      transaction_date: "2026-11-27",
      planned: null,
      actual: { income_vnd: 0, expense_vnd: -200, net_vnd: 200 },
      projected_actual: { income_vnd: 0, expense_vnd: -150, net_vnd: 150 },
      variance: null,
    },
  };
}

it("shows a signed refund-day preview without inventing planned values and replays an uncertain confirm with the same key after version bump", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(ok(draft()))
    .mockRejectedValueOnce(new TypeError("simulated lost response"))
    .mockResolvedValueOnce(ok({
      draft_id: "reconciliation-draft-1",
      status: "committed",
      version: 2,
      transaction_ids: ["transaction-1"],
      transaction_count: 1,
      committed_at: "2026-11-30T00:00:00Z",
    }));
  vi.stubGlobal("fetch", fetchMock);
  const user = userEvent.setup();
  const refetch = vi.fn();
  const view = render(<ReconciliationFlow token={SESSION.token} session={SESSION} profile={PROFILE} refetch={refetch} />);
  await user.click(screen.getByText("Đối soát giao dịch trong dữ liệu demo"));
  await user.type(screen.getByRole("textbox", { name: "Số tiền dòng 1" }), "50");
  await user.click(screen.getByRole("button", { name: "Xem trước đối soát" }));

  await screen.findByRole("heading", { name: "Xem trước đối soát · 2026-11-27" });
  expect(screen.getByText("Không có kế hoạch tại ngày này.")).toBeTruthy();
  expect(screen.getByText("Thu 0 đ · Chi -150 đ")).toBeTruthy();
  const [, draftCall] = fetchMock.mock.calls[0] as [string, RequestInit];
  const body = JSON.parse(String(draftCall.body)) as { transaction_date: string; entries: Array<{ entry_id: string }> };
  const stableEntryId = body.entries[0]?.entry_id;
  expect(body.transaction_date).toBe(SESSION.history_end);
  expect(stableEntryId).toMatch(/^[0-9a-f-]{36}$/i);

  await user.click(screen.getByRole("button", { name: "Xác nhận đối soát" }));
  await screen.findByRole("alert");
  const stored = JSON.parse(sessionStorage.getItem(`fintwin.reconciliationDraft.${SESSION.session_id}`) ?? "null") as {
    attempted: boolean;
    idempotencyKey: string;
    entries: Array<{ entry_id: string }>;
  };
  expect(stored.attempted).toBe(true);
  expect(stored.entries[0]?.entry_id).toBe(stableEntryId);

  view.rerender(
    <ReconciliationFlow token={SESSION.token} session={SESSION} profile={{ ...PROFILE, version: 2 }} refetch={refetch} />,
  );
  expect(screen.getByRole("heading", { name: "Xem trước đối soát · 2026-11-27" })).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Thử lại cùng mã xác nhận" }));
  expect(await screen.findByText(/1 giao dịch đã được thêm/)).toBeTruthy();
  const confirmCalls = fetchMock.mock.calls.filter(([url]) => String(url).includes("/ledger/reconciliation/drafts/reconciliation-draft-1/confirm"));
  expect(confirmCalls).toHaveLength(2);
  for (const [, call] of confirmCalls) {
    expect((call?.headers as Record<string, string>)["Idempotency-Key"]).toBe(stored.idempotencyKey);
  }
  expect(refetch).toHaveBeenCalledTimes(1);
});

it("preserves an entry UUID through cancel and re-preview, and reports stale preview conflicts", async () => {
  const conflict = {
    ok: false,
    status: 409,
    headers: new Headers(),
    clone: () => ({ json: async () => ({ detail: "stale version" }) }),
  };
  const fetchMock = vi.fn().mockResolvedValueOnce(ok(draft())).mockResolvedValueOnce(conflict);
  vi.stubGlobal("fetch", fetchMock);
  const user = userEvent.setup();
  const refetch = vi.fn();
  render(<ReconciliationFlow token={SESSION.token} session={SESSION} profile={PROFILE} refetch={refetch} />);
  await user.click(screen.getByText("Đối soát giao dịch trong dữ liệu demo"));
  await user.type(screen.getByRole("textbox", { name: "Số tiền dòng 1" }), "500");
  await user.click(screen.getByRole("button", { name: "Xem trước đối soát" }));
  await screen.findByRole("heading", { name: "Xem trước đối soát · 2026-11-27" });
  const [, firstCall] = fetchMock.mock.calls[0] as [string, RequestInit];
  const firstBody = JSON.parse(String(firstCall.body)) as { entries: Array<{ entry_id: string }> };
  const entryId = firstBody.entries[0]?.entry_id;

  await user.click(screen.getByRole("button", { name: "Hủy bản xem trước" }));
  await user.click(screen.getByRole("button", { name: "Xem trước đối soát" }));
  await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Hồ sơ hoặc dòng đối soát đã thay đổi"));
  const [, secondCall] = fetchMock.mock.calls[1] as [string, RequestInit];
  const secondBody = JSON.parse(String(secondCall.body)) as { entries: Array<{ entry_id: string }> };
  expect(secondBody.entries[0]?.entry_id).toBe(entryId);
  expect(refetch).toHaveBeenCalledTimes(1);
});
