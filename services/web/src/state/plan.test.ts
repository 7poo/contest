// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { usePlanDraft } from "./plan";
import type { Profile, SimulatePurchaseResult } from "../api";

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

const PURCHASE_RESULT: SimulatePurchaseResult = {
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
  const { result } = renderHook(() => usePlanDraft("token", PROFILE, { onCommitted, refetch }, "session-a"));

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

it("adopts an agent-created draft into the explicit preview/confirm flow without committing on the response", async () => {
  const draftResponse = {
    draft_id: "agent-draft1",
    status: "pending" as const,
    base_snapshot_id: "snap1",
    base_version: 1,
    preview: {
      scenario_id: "scenario-agent1",
      scenario_kind: "purchase",
      assumptions: { amount_vnd: 25_000_000, purchase_date: "2026-11-28", horizon_date: "2027-11-28" },
      result: PURCHASE_RESULT,
      note: "",
    },
  };
  const receipt = {
    plan_id: "plan-agent1",
    draft_id: "agent-draft1",
    status: "committed",
    version: 2,
    committed_at: "2026-11-28T00:00:00Z",
  };
  const fetchMock = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => receipt });
  vi.stubGlobal("fetch", fetchMock);
  const onCommitted = vi.fn();
  const { result } = renderHook(() => usePlanDraft("token", PROFILE, { onCommitted, refetch: vi.fn() }, "session-a"));

  await act(async () => {
    result.current.adoptServerDraft(draftResponse);
  });

  expect(result.current.pendingDraft?.draftId).toBe("agent-draft1");
  expect(result.current.pendingDraft?.planPreview).toEqual(draftResponse.preview);
  expect(fetchMock).not.toHaveBeenCalled();
  const idempotencyKey = result.current.pendingDraft?.idempotencyKey;
  expect(idempotencyKey).toBeTruthy();

  await act(async () => {
    await result.current.confirmDraft();
  });

  expect(fetchMock).toHaveBeenCalledTimes(1);
  const [confirmUrl, confirmCall] = fetchMock.mock.calls[0] as [string, RequestInit];
  expect(confirmUrl).toContain("/plans/agent-draft1/confirm");
  expect(confirmCall.headers).toMatchObject({ "Idempotency-Key": idempotencyKey });
  expect(onCommitted).toHaveBeenCalledWith(receipt);
});

it("hides and clears a stored draft when its session or profile snapshot no longer matches", async () => {
  const draftResponse = {
    draft_id: "agent-draft-stale",
    status: "pending" as const,
    base_snapshot_id: "snap1",
    base_version: 1,
    preview: {
      scenario_id: "scenario-stale",
      scenario_kind: "purchase",
      assumptions: {},
      result: PURCHASE_RESULT,
      note: "",
    },
  };
  const fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  const callbacks = { onCommitted: vi.fn(), refetch: vi.fn() };
  const { result, rerender } = renderHook(
    ({ sessionId, profile }) => usePlanDraft("token", profile, callbacks, sessionId),
    { initialProps: { sessionId: "session-a", profile: PROFILE } },
  );

  act(() => result.current.adoptServerDraft(draftResponse));
  expect(result.current.pendingDraft?.sessionId).toBe("session-a");
  expect(sessionStorage.getItem("fintwin.planDraft")).not.toBeNull();

  rerender({ sessionId: "session-b", profile: PROFILE });
  expect(result.current.pendingDraft).toBeNull();
  await waitFor(() => expect(sessionStorage.getItem("fintwin.planDraft")).toBeNull());

  act(() => result.current.adoptServerDraft(draftResponse));
  expect(result.current.pendingDraft?.sessionId).toBe("session-b");
  rerender({ sessionId: "session-b", profile: { ...PROFILE, snapshot_id: "snap2" } });
  expect(result.current.pendingDraft).toBeNull();
  await waitFor(() => expect(sessionStorage.getItem("fintwin.planDraft")).toBeNull());
  await act(async () => result.current.confirmDraft());
  expect(fetchMock).not.toHaveBeenCalled();
});

it("keeps the same draft and idempotency key through reload until the session and profile have loaded", async () => {
  const draftResponse = {
    draft_id: "agent-draft-reload",
    status: "pending" as const,
    base_snapshot_id: "snap1",
    base_version: 1,
    preview: {
      scenario_id: "scenario-reload",
      scenario_kind: "purchase",
      assumptions: {},
      result: PURCHASE_RESULT,
      note: "",
    },
  };
  const callbacks = { onCommitted: vi.fn(), refetch: vi.fn() };
  const first = renderHook(() => usePlanDraft("token", PROFILE, callbacks, "session-a"));
  act(() => first.result.current.adoptServerDraft(draftResponse));
  const originalKey = first.result.current.pendingDraft?.idempotencyKey;
  expect(originalKey).toBeTruthy();
  first.unmount();

  const reloaded = renderHook(
    ({ sessionId, profile }) => usePlanDraft("token", profile, callbacks, sessionId),
    { initialProps: { sessionId: null as string | null, profile: null as Profile | null } },
  );
  expect(reloaded.result.current.pendingDraft).toBeNull();
  expect(sessionStorage.getItem("fintwin.planDraft")).not.toBeNull();

  reloaded.rerender({ sessionId: "session-a", profile: PROFILE });
  expect(reloaded.result.current.pendingDraft?.draftId).toBe("agent-draft-reload");
  expect(reloaded.result.current.pendingDraft?.idempotencyKey).toBe(originalKey);
  expect(sessionStorage.getItem("fintwin.planDraft")).not.toBeNull();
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
  const { result } = renderHook(() => usePlanDraft("token", PROFILE, { onCommitted, refetch }, "session-a"));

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
  const { result } = renderHook(() => usePlanDraft("token", PROFILE, { onCommitted: vi.fn(), refetch }, "session-a"));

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
    usePlanDraft("token", PROFILE, { onCommitted: vi.fn(), refetch: vi.fn() }, "session-a"),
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
