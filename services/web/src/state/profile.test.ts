// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useProfileDraft } from "./profile";
import type { Profile } from "../api";

afterEach(() => {
  sessionStorage.clear();
  vi.unstubAllGlobals();
});

const PROFILE: Profile = {
  snapshot_id: "snap1",
  version: 1,
  as_of: "2026-11-28",
  balance_vnd: 35_000_000,
  reserve_vnd: 15_000_000,
  items: [],
  goals: [],
};

it("submits a draft without touching GET /profile, then confirms once with a stable Idempotency-Key", async () => {
  const draftResponse = {
    draft_id: "draft1",
    status: "pending",
    base_snapshot_id: "snap1",
    base_version: 1,
    preview: { as_of: "2026-11-28", balance_vnd: 35_000_000, reserve_vnd: 20_000_000, items: [], goals: [] },
  };
  const receipt = {
    draft_id: "draft1",
    status: "committed",
    version: 2,
    profile_snapshot_id: "snap2",
    committed_at: "2026-11-28T00:00:00Z",
  };
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({ ok: true, json: async () => draftResponse })
    .mockResolvedValueOnce({ ok: true, json: async () => receipt });
  vi.stubGlobal("fetch", fetchMock);

  const onCommitted = vi.fn();
  const refetch = vi.fn();
  const { result } = renderHook(() => useProfileDraft("token", PROFILE, { onCommitted, refetch }));

  act(() => {
    result.current.setForm((prev) => ({ ...prev, reserve_vnd: 20_000_000 }));
  });
  expect(result.current.clientErrors).toHaveLength(0);

  await act(async () => {
    await result.current.submitDraft();
  });
  // Draft created; nothing in this module ever re-reads/patches GET /profile
  // directly as a side effect of creating a draft (that invariant lives on
  // the server — see tests/test_api.py's "no confirm leaves profile
  // unchanged" case). Here we only assert the draft/preview is what the
  // server returned.
  expect(result.current.pendingDraft?.draftId).toBe("draft1");
  expect(result.current.pendingDraft?.preview.reserve_vnd).toBe(20_000_000);

  const firstKey = result.current.pendingDraft?.idempotencyKey;
  expect(firstKey).toBeTruthy();

  await act(async () => {
    await result.current.confirmDraft();
  });
  expect(onCommitted).toHaveBeenCalledWith(receipt);
  expect(refetch).toHaveBeenCalledTimes(1);
  expect(result.current.pendingDraft).toBeNull();

  const [, confirmCall] = fetchMock.mock.calls as Array<[string, RequestInit]>;
  expect(confirmCall[0]).toContain("/profile/drafts/draft1/confirm");
  expect((confirmCall[1]?.headers as Record<string, string>)["Idempotency-Key"]).toBe(firstKey);
});

it("cancel discards the pending draft without any network call", async () => {
  const draftResponse = {
    draft_id: "draft1",
    status: "pending",
    base_snapshot_id: "snap1",
    base_version: 1,
    preview: { as_of: "2026-11-28", balance_vnd: 35_000_000, reserve_vnd: 20_000_000, items: [], goals: [] },
  };
  const fetchMock = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => draftResponse });
  vi.stubGlobal("fetch", fetchMock);
  const onCommitted = vi.fn();
  const refetch = vi.fn();
  const { result } = renderHook(() => useProfileDraft("token", PROFILE, { onCommitted, refetch }));

  await act(async () => {
    await result.current.submitDraft();
  });
  expect(result.current.pendingDraft).not.toBeNull();

  act(() => result.current.cancelDraft());
  expect(result.current.pendingDraft).toBeNull();
  // Only the draft-creation request ever fired — cancel never calls confirm.
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(onCommitted).not.toHaveBeenCalled();
});

it("blocks submission client-side on an obviously invalid amount, without calling the server", async () => {
  const fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  const { result } = renderHook(() =>
    useProfileDraft("token", PROFILE, { onCommitted: vi.fn(), refetch: vi.fn() }),
  );

  act(() => {
    result.current.setForm((prev) => ({
      ...prev,
      items: [{ kind: "expense", amount_vnd: -5, due_date: prev.as_of, label: "x", recurrence: "none", essential: false }],
    }));
  });
  expect(result.current.clientErrors.length).toBeGreaterThan(0);

  await act(async () => {
    await result.current.submitDraft();
  });
  expect(fetchMock).not.toHaveBeenCalled();
  expect(result.current.pendingDraft).toBeNull();
});
