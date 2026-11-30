import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import type {
  OptimizationScenarioResult,
  PlanDraftPreview,
  PlanDraftResponse,
  Profile,
  Receipt,
  SimulatePurchaseResult,
} from "../api";

/**
 * F06's plan draft/confirm/restore flow (docs/release-plan-fe.md F06.1-F06.4),
 * mirroring `state/profile.ts`'s `useProfileDraft` pattern: a plan write only
 * ever commits through draft -> explicit UI confirm tap -> idempotent
 * `POST /plans/{draft_id}/confirm` -> receipt (AGENTS.md). Nothing here ever
 * calls confirm on its own, from a timer, or from voice/model text.
 *
 * Covers two draft kinds behind one pending-draft slot (only one plan draft
 * can be pending at a time, same simplicity as the profile-draft flow):
 *  - "plan": `POST /plans/drafts` from an already-computed `scenario_id`
 *    (F06's wiring of the real scenario-based shape B07.1 shipped).
 *  - "restore": `POST /plans/{plan_id}/restore-drafts` from an old committed
 *    plan (F06.4) — still requires the same explicit confirm tap, never
 *    auto-confirmed.
 */

export type PlanDraftKind = "plan" | "restore";

export interface PendingPlanDraft {
  draftId: string;
  /** Authenticated owner for which the server created this draft. */
  sessionId: string;
  /** Generated once with crypto.randomUUID() per draft (F06.2) and kept
   * stable across retries of the same draft, including a reload of this tab. */
  idempotencyKey: string;
  baseSnapshotId: string;
  baseVersion: number;
  kind: PlanDraftKind;
  /** Present when kind === "plan": the server-rederived scenario preview. */
  planPreview?: PlanDraftPreview;
  /** Present when kind === "restore": the restored-from plan's own flat
   * committed result (no scenario_id/assumptions — it was never recomputed). */
  restorePreview?: SimulatePurchaseResult | OptimizationScenarioResult;
  /** Present when kind === "restore": the plan id this draft would append after. */
  previousPlanId?: string;
}

const DRAFT_STORAGE_KEY = "fintwin.planDraft";

function readStoredDraft(): PendingPlanDraft | null {
  try {
    const raw = sessionStorage.getItem(DRAFT_STORAGE_KEY);
    if (!raw) return null;
    const value: unknown = JSON.parse(raw);
    if (!value || typeof value !== "object" || Array.isArray(value)) {
      sessionStorage.removeItem(DRAFT_STORAGE_KEY);
      return null;
    }
    const candidate = value as Partial<PendingPlanDraft>;
    const isCommonShape =
      typeof candidate.draftId === "string" &&
      candidate.draftId.length > 0 &&
      typeof candidate.sessionId === "string" &&
      candidate.sessionId.length > 0 &&
      typeof candidate.idempotencyKey === "string" &&
      candidate.idempotencyKey.length > 0 &&
      typeof candidate.baseSnapshotId === "string" &&
      candidate.baseSnapshotId.length > 0 &&
      typeof candidate.baseVersion === "number" &&
      Number.isSafeInteger(candidate.baseVersion) &&
      candidate.baseVersion >= 1;
    if (
      isCommonShape &&
      ((candidate.kind === "plan" && typeof candidate.planPreview === "object" && candidate.planPreview !== null) ||
        (candidate.kind === "restore" && typeof candidate.restorePreview === "object" && candidate.restorePreview !== null))
    ) {
      return candidate as PendingPlanDraft;
    }
    sessionStorage.removeItem(DRAFT_STORAGE_KEY);
    return null;
  } catch {
    sessionStorage.removeItem(DRAFT_STORAGE_KEY);
    return null;
  }
}

function writeStoredDraft(draft: PendingPlanDraft | null): void {
  try {
    if (draft) sessionStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(draft));
    else sessionStorage.removeItem(DRAFT_STORAGE_KEY);
  } catch {
    // Storage can throw in locked-down browser contexts; in-memory state
    // still works for the current render, it just won't survive a reload.
  }
}

export interface PlanDraftCallbacks {
  /** Called once a plan draft's receipt comes back, so the caller can drop
   * any UI tied to the old plan list before refetch() lands (mirrors F03.4). */
  onCommitted: (receipt: Receipt) => void;
  /** Called after a successful commit, and also after a stale/missing-draft
   * conflict, so the caller re-reads GET /plans (and /profile) instead of
   * this module ever patching local state by hand. */
  refetch: () => void;
}

export interface PlanDraftState {
  pendingDraft: PendingPlanDraft | null;
  creating: boolean;
  confirming: boolean;
  error: string;
  /** F06's "lưu phương án này" action: build a plan draft from an
   * already-created scenario_id (from /tools/simulate-purchase or
   * /tools/optimize-goals), pinned to the profile's current snapshot/version. */
  createFromScenario: (scenarioId: string, note?: string) => Promise<void>;
  /** Adopts a server-created agent draft into the same explicit confirm UI. */
  adoptServerDraft: (response: PlanDraftResponse) => void;
  /** F06.4's "khôi phục phương án cũ" action: build a restore draft from an
   * old committed plan id. Never auto-confirms — still lands on the same
   * preview + explicit confirm tap below. */
  createFromPlan: (planId: string) => Promise<void>;
  confirmDraft: () => Promise<void>;
  cancelDraft: () => void;
  /** A plan draft the assistant already created on the server (`ui.draft` event from
   * POST /agent/turns): shown for the same explicit confirm tap, never auto-confirmed. */
  adoptDraft: (response: PlanDraftResponse) => void;
}

export function usePlanDraft(
  token: string | null,
  profile: Profile | null,
  callbacks: PlanDraftCallbacks,
  sessionId: string | null,
): PlanDraftState {
  const [pendingDraft, setPendingDraft] = useState<PendingPlanDraft | null>(readStoredDraft);
  const [creating, setCreating] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState("");
  const currentContextRef = useRef({ sessionId, snapshotId: profile?.snapshot_id ?? null, version: profile?.version ?? null });
  currentContextRef.current = { sessionId, snapshotId: profile?.snapshot_id ?? null, version: profile?.version ?? null };
  const contextLoaded = Boolean(sessionId && profile);
  const pendingDraftIsCurrent = Boolean(
    pendingDraft &&
      profile &&
      sessionId &&
      pendingDraft.sessionId === sessionId &&
      pendingDraft.baseSnapshotId === profile.snapshot_id &&
      pendingDraft.baseVersion === profile.version,
  );
  const visiblePendingDraft = contextLoaded && pendingDraftIsCurrent ? pendingDraft : null;

  useEffect(() => {
    // Keep a stored draft through the session/profile bootstrap on reload.
    // Once both are loaded, a mismatch is stale and must be removed.
    if (!contextLoaded || !pendingDraft || pendingDraftIsCurrent) return;
    writeStoredDraft(null);
    setPendingDraft(null);
    setError("Bản nháp thuộc phiên hoặc snapshot cũ nên đã bị xóa. Hãy yêu cầu tạo lại.");
  }, [contextLoaded, pendingDraft, pendingDraftIsCurrent]);

  const createFromScenario = useCallback(
    async (scenarioId: string, note = "") => {
      if (!token || !profile || !sessionId || creating || pendingDraftIsCurrent) return;
      setCreating(true);
      setError("");
      try {
        const response = await api.createPlanDraft(token, {
          scenario_id: scenarioId,
          note,
          base_snapshot_id: profile.snapshot_id,
          base_version: profile.version,
        });
        const current = currentContextRef.current;
        if (
          current.sessionId !== sessionId ||
          current.snapshotId !== profile.snapshot_id ||
          current.version !== profile.version ||
          response.base_snapshot_id !== profile.snapshot_id ||
          response.base_version !== profile.version
        ) {
          callbacks.refetch();
          setError("Hồ sơ đã thay đổi trước khi bản nháp hiển thị. Hãy tải lại và tính lại phương án.");
          return;
        }
        const stored: PendingPlanDraft = {
          draftId: response.draft_id,
          sessionId,
          idempotencyKey: crypto.randomUUID(),
          baseSnapshotId: response.base_snapshot_id,
          baseVersion: response.base_version,
          kind: "plan",
          planPreview: response.preview,
        };
        writeStoredDraft(stored);
        setPendingDraft(stored);
      } catch (cause) {
        if (cause instanceof ApiError && cause.code === "conflict") {
          setError(
            "Hồ sơ hoặc phương án đã thay đổi trước khi lưu. Hãy tải lại và tính lại phương án rồi thử lưu lại.",
          );
          callbacks.refetch();
        } else if (cause instanceof ApiError && cause.code === "not_found") {
          setError("Không tìm thấy phương án này nữa — hãy mô phỏng lại rồi thử lưu lại.");
        } else if (cause instanceof ApiError && cause.detail) {
          setError(cause.detail);
        } else {
          setError("Không tạo được bản nháp kế hoạch. Hãy thử lại.");
        }
      } finally {
        setCreating(false);
      }
    },
    [token, profile, sessionId, creating, pendingDraftIsCurrent, callbacks],
  );

  const adoptServerDraft = useCallback(
    (response: PlanDraftResponse) => {
      if (!profile || !sessionId) return;
      if (pendingDraft?.draftId === response.draft_id && pendingDraftIsCurrent) return;
      if (pendingDraftIsCurrent || creating) {
        setError("Đang có một bản nháp khác. Hãy xác nhận hoặc hủy bản nháp đó trước.");
        return;
      }
      if (
        response.status !== "pending" ||
        response.base_snapshot_id !== profile.snapshot_id ||
        response.base_version !== profile.version
      ) {
        setError("Hồ sơ đã thay đổi trước khi bản nháp hiển thị. Hãy tải lại và yêu cầu tính lại.");
        callbacks.refetch();
        return;
      }
      const stored: PendingPlanDraft = {
        draftId: response.draft_id,
        sessionId,
        idempotencyKey: crypto.randomUUID(),
        baseSnapshotId: response.base_snapshot_id,
        baseVersion: response.base_version,
        kind: "plan",
        planPreview: response.preview,
      };
      writeStoredDraft(stored);
      setPendingDraft(stored);
      setError("");
    },
    [profile, sessionId, pendingDraft, pendingDraftIsCurrent, creating, callbacks],
  );

  const createFromPlan = useCallback(
    async (planId: string) => {
      if (!token || !profile || !sessionId || creating || pendingDraftIsCurrent) return;
      setCreating(true);
      setError("");
      try {
        const response = await api.restorePlanDraft(token, planId);
        const current = currentContextRef.current;
        if (
          current.sessionId !== sessionId ||
          current.snapshotId !== profile.snapshot_id ||
          current.version !== profile.version ||
          response.base_snapshot_id !== profile.snapshot_id ||
          response.base_version !== profile.version
        ) {
          callbacks.refetch();
          setError("Hồ sơ đã thay đổi trước khi bản nháp hiển thị. Hãy tải lại và thử khôi phục lại.");
          return;
        }
        const stored: PendingPlanDraft = {
          draftId: response.draft_id,
          sessionId,
          idempotencyKey: crypto.randomUUID(),
          baseSnapshotId: response.base_snapshot_id,
          baseVersion: response.base_version,
          kind: "restore",
          restorePreview: response.preview,
          previousPlanId: planId,
        };
        writeStoredDraft(stored);
        setPendingDraft(stored);
      } catch (cause) {
        if (cause instanceof ApiError && cause.code === "not_found") {
          setError("Không tìm thấy kế hoạch cũ này — có thể đã bị xem ở phiên khác.");
        } else if (cause instanceof ApiError && cause.detail) {
          setError(cause.detail);
        } else {
          setError("Không khôi phục được kế hoạch cũ. Hãy thử lại.");
        }
      } finally {
        setCreating(false);
      }
    },
    [token, profile, sessionId, creating, pendingDraftIsCurrent, callbacks],
  );

  const confirmDraft = useCallback(async () => {
    if (!token || !pendingDraft || confirming) return;
    if (!sessionId || !profile) return;
    if (
      pendingDraft.sessionId !== sessionId ||
      pendingDraft.baseSnapshotId !== profile.snapshot_id ||
      pendingDraft.baseVersion !== profile.version
    ) {
      writeStoredDraft(null);
      setPendingDraft(null);
      setError("Bản nháp đã hết hạn hoặc thuộc snapshot khác. Hãy yêu cầu tạo lại.");
      return;
    }
    setConfirming(true);
    setError("");
    try {
      // A retry of this exact draft reuses the same Idempotency-Key, so the
      // server returns the identical Receipt for a replay instead of an
      // error (docs/api-contract.md's Receipt row) — no special-casing is
      // needed here beyond never generating a new key for the same draft.
      const receipt = await api.confirmPlan(token, pendingDraft.draftId, pendingDraft.idempotencyKey);
      writeStoredDraft(null);
      setPendingDraft(null);
      callbacks.onCommitted(receipt);
      callbacks.refetch();
    } catch (cause) {
      if (cause instanceof ApiError && (cause.code === "conflict" || cause.code === "not_found")) {
        // F06.4: a stale/expired/already-committed draft is surfaced clearly
        // and tells the user to recompute, never fails silently.
        writeStoredDraft(null);
        setPendingDraft(null);
        setError(
          cause.code === "conflict"
            ? "Hồ sơ đã thay đổi trước khi xác nhận. Hãy tính lại phương án (hoặc khôi phục lại) rồi thử lưu lại."
            : "Không tìm thấy bản nháp (có thể đã hết hạn hoặc đã được xác nhận). Hãy tạo lại.",
        );
        callbacks.refetch();
      } else {
        // Leave the draft pending: the Idempotency-Key is stable, so tapping
        // Xác nhận again safely replays the same request instead of
        // double-applying it.
        setError("Không xác nhận được lúc này. Hãy thử lại — hệ thống sẽ dùng lại cùng mã xác nhận.");
      }
    } finally {
      setConfirming(false);
    }
  }, [token, pendingDraft, confirming, sessionId, profile, callbacks]);

  const cancelDraft = useCallback(() => {
    // AGENTS.md: "Hủy" never writes anything — no network call here.
    writeStoredDraft(null);
    setPendingDraft(null);
    setError("");
  }, []);

  const adoptDraft = useCallback((response: PlanDraftResponse) => {
    const stored: PendingPlanDraft = {
      draftId: response.draft_id,
      idempotencyKey: crypto.randomUUID(),
      baseSnapshotId: response.base_snapshot_id,
      baseVersion: response.base_version,
      kind: "plan",
      planPreview: response.preview,
    };
    writeStoredDraft(stored);
    setPendingDraft(stored);
    setError("");
  }, []);

  return {
    pendingDraft: visiblePendingDraft,
    creating,
    confirming,
    error,
    createFromScenario,
    adoptServerDraft,
    createFromPlan,
    confirmDraft,
    cancelDraft,
    adoptDraft,
  };
}
