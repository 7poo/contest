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

it("answering a suggestion calls the real safe-to-spend tool and renders the server's amount, formatted as VND", async () => {
  const safeSpendBody = {
    snapshot_id: "snap1",
    horizon_date: "2026-12-28",
    available_vnd: 12_000_000,
    shortfall_vnd: 0,
    minimum_balance_vnd: 20_000_000,
    reserve_vnd: 15_000_000,
    series: [],
  };
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({ session_id: "s1", snapshot_id: "snap1", version: 1, token: "secret" }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => PROFILE_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => PLANS_BODY })
    .mockResolvedValueOnce({ ok: true, json: async () => safeSpendBody });
  vi.stubGlobal("fetch", fetchMock);
  const user = userEvent.setup();
  render(<App />);

  await user.click(screen.getByRole("button", { name: "Tạo phiên demo" }));
  await screen.findByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");

  await user.click(screen.getByRole("button", { name: /Mức chi an toàn tháng này/ }));

  await waitFor(() => expect(screen.getByText("12.000.000 đ")).toBeTruthy());
  // The card shows the server's own numbers, not a client-recomputed figure.
  expect(screen.getByText("35.000.000 đ")).toBeTruthy();
  expect(screen.getByText("15.000.000 đ")).toBeTruthy();

  const [, , , safeSpendCall] = fetchMock.mock.calls as Array<[string, RequestInit]>;
  expect(safeSpendCall[0]).toContain("/tools/safe-to-spend");
  expect(safeSpendCall[1]?.headers).toMatchObject({ Authorization: "Bearer secret" });
});
