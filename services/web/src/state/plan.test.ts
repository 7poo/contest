// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { usePlanDraft } from "./plan";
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
  goals: [{ name: "Quỹ khẩn cấp", target_vnd: 20_000_000, funded_vnd: 0, deadline: "2027-11-28", priority: 1, id: "goal1" }],
};

const PURCHASE_RESULT = {
  snapshot_id: "snap1",
  payment_type: "cash",
  amount_vnd: 25_000_000,
  total_cost_vnd: 25_000_000,
  fees_vnd: 0,
  minimum_balance_vnd: 10_000_000,
  reserve_shortfall_vnd: 0,
  schedule: [],
  series: [],
};

it("creates a plan draft from a real scenario_id (the B07.1 shape), then confirms once with a stable Idempotency-Key", async () => {
  const draftResponse = {
    draft_id: "draft1",
    status: "pending",
    base_snapshot_id: "snap1",
    base_version: 1,
    preview: {
      scenario_id: "scenario1",
      scenario_kind: "purchase",
      assumptions: { amount_vnd: 25_000_000, purchase_date: "2026-11-28", horizon_date: "2027-11-28" },
      result: PURCHASE_RESULT,
      note: "",
    },
  };
  const receipt = {
    plan_id: "plan1",
    draft_id: "draft1",
    status: "committed",
    version: 1,
    committed_at: "2026-11-28T00:00:00Z",
  };
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({ ok: true, json: async () => draftResponse })
    .mockResolvedValueOnce({ ok: true, json: async () => receipt });
  vi.stubGlobal("fetch", fetchMock);

  const onCommitted = vi.fn();
  const refetch = vi.fn();
  const { result } = renderHook(() => usePlanDraft("token", PROFILE, { onCommitted, refetch }));

  await act(async () => {
    await result.current.createFromScenario("scenario1");
  });

  // The request body sent to /plans/drafts carries only scenario_id/note/
  // base_snapshot_id/base_version -- never a money field (B07.1's hard
  // cutover from the old flat purchase-parameter shape).
  const [[draftUrl, draftCall]] = fetchMock.mock.calls as Array<[string, RequestInit]>;
  expect(draftUrl).toContain("/plans/drafts");
  const sentBody = JSON.parse(draftCall.body as string);
  expect(sentBody).toEqual({
    scenario_id: "scenario1",
    note: "",
    base_snapshot_id: "snap1",
    base_version: 1,
  });

  expect(result.current.pendingDraft?.draftId).toBe("draft1");
  expect(result.current.pendingDraft?.kind).toBe("plan");
  expect(result.current.pendingDraft?.planPreview?.result).toEqual(PURCHASE_RESULT);

  const firstKey = result.current.pendingDraft?.idempotencyKey;
  expect(firstKey).toBeTruthy();

  await act(async () => {
    await result.current.confirmDraft();
  });
  expect(onCommitted).toHaveBeenCalledWith(receipt);
  expect(refetch).toHaveBeenCalledTimes(1);
  expect(result.current.pendingDraft).toBeNull();

  const [, confirmCall] = fetchMock.mock.calls as Array<[string, RequestInit]>;
  expect(confirmCall[0]).toContain("/plans/draft1/confirm");
  expect((confirmCall[1]?.headers as Record<string, string>)["Idempotency-Key"]).toBe(firstKey);
});

it("cancel discards the pending plan draft without any network call", async () => {
  const draftResponse = {
    draft_id: "draft1",
    status: "pending",
    base_snapshot_id: "snap1",
    base_version: 1,
    preview: {
      scenario_id: "scenario1",
      scenario_kind: "purchase",
      assumptions: {},
      result: PURCHASE_RESULT,
      note: "",
    },
  };
  const fetchMock = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => draftResponse });
  vi.stubGlobal("fetch", fetchMock);
  const onCommitted = vi.fn();
  const refetch = vi.fn();
  const { result } = renderHook(() => usePlanDraft("token", PROFILE, { onCommitted, refetch }));

  await act(async () => {
    await result.current.createFromScenario("scenario1");
  });
  expect(result.current.pendingDraft).not.toBeNull();

  act(() => result.current.cancelDraft());
  expect(result.current.pendingDraft).toBeNull();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(onCommitted).not.toHaveBeenCalled();
});

it("a 409 at confirm time (stale snapshot) clears the draft and tells the caller to refetch/recompute, rather than failing silently", async () => {
  const draftResponse = {
    draft_id: "draft1",
    status: "pending",
    base_snapshot_id: "snap1",
    base_version: 1,
    preview: { scenario_id: "scenario1", scenario_kind: "purchase", assumptions: {}, result: PURCHASE_RESULT, note: "" },
  };
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce({ ok: true, json: async () => draftResponse })
    .mockResolvedValueOnce({
      ok: false,
      status: 409,
      headers: new Headers(),
      json: async () => ({ detail: "snapshot changed; recreate draft" }),
      clone() {
        return this;
      },
    });
  vi.stubGlobal("fetch", fetchMock);
  const refetch = vi.fn();
  const { result } = renderHook(() => usePlanDraft("token", PROFILE, { onCommitted: vi.fn(), refetch }));

  await act(async () => {
    await result.current.createFromScenario("scenario1");
  });
  await act(async () => {
    await result.current.confirmDraft();
  });

  expect(result.current.pendingDraft).toBeNull();
  expect(result.current.error).toContain("tính lại");
  expect(refetch).toHaveBeenCalledTimes(1);
});

it("restoring an old plan only creates a pending draft -- it never calls confirm on its own", async () => {
  const restoreResponse = {
    draft_id: "draft2",
    status: "pending",
    base_snapshot_id: "snap1",
    base_version: 1,
    preview: PURCHASE_RESULT,
  };
  const fetchMock = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => restoreResponse });
  vi.stubGlobal("fetch", fetchMock);
  const { result } = renderHook(() =>
    usePlanDraft("token", PROFILE, { onCommitted: vi.fn(), refetch: vi.fn() }),
  );

  await act(async () => {
    await result.current.createFromPlan("old-plan-1");
  });

  expect(fetchMock).toHaveBeenCalledTimes(1);
  const [restoreUrl] = fetchMock.mock.calls[0] as [string, RequestInit];
  expect(restoreUrl).toContain("/plans/old-plan-1/restore-drafts");
  expect(result.current.pendingDraft?.kind).toBe("restore");
  expect(result.current.pendingDraft?.previousPlanId).toBe("old-plan-1");
  expect(result.current.pendingDraft?.restorePreview).toEqual(PURCHASE_RESULT);
  // Only the restore-draft creation request fired -- confirm is a separate,
  // explicit action (F06.4: restoring never auto-confirms).
  expect(fetchMock).toHaveBeenCalledTimes(1);
});
