import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import type { CashflowItemInput, GoalInput, Profile, ProfilePreview, Receipt } from "../api";
import { isIsoDate } from "./dates";

/**
 * Editable profile fields — exactly the body of `ProfileDraftRequest` minus
 * the server-owned `base_snapshot_id`/`base_version` (those are read from
 * the current `Profile` at submit time, never typed by the user). Money
 * fields stay plain `number`s so the client always sends a real JSON
 * integer; the backend's `strict=True` Pydantic fields reject a numeric
 * string, so this module never builds one.
 */
export interface ProfileFormValues {
  balance_vnd: number;
  reserve_vnd: number;
  as_of: string;
  items: CashflowItemInput[];
  goals: GoalInput[];
}

function emptyForm(): ProfileFormValues {
  return { balance_vnd: 0, reserve_vnd: 0, as_of: new Date().toISOString().slice(0, 10), items: [], goals: [] };
}

function formFromProfile(profile: Profile): ProfileFormValues {
  return {
    balance_vnd: profile.balance_vnd,
    reserve_vnd: profile.reserve_vnd,
    as_of: profile.as_of,
    items: profile.items.map((item) => ({ ...item })),
    goals: profile.goals.map((goal) => ({ ...goal })),
  };
}

/**
 * FE-side validation only *guides* the user (AGENTS.md / F03.2: "FE validate
 * để hướng dẫn nhưng backend vẫn là biên tin cậy"). It mirrors the shape of
 * the server's real checks (services/api/fintwin/app.py's
 * `ProfileDraftRequest`/`CashflowItemInput`/`GoalInput`) closely enough to
 * catch obvious mistakes before a round trip, but it is never treated as a
 * substitute for the server rejecting bad input with a real 422.
 */
export function validateProfileForm(form: ProfileFormValues): string[] {
  const errors: string[] = [];
  if (!Number.isInteger(form.balance_vnd) || form.balance_vnd < 0) {
    errors.push("Số dư phải là số nguyên VND, không âm.");
  }
  if (!Number.isInteger(form.reserve_vnd) || form.reserve_vnd < 0) {
    errors.push("Sàn dự phòng phải là số nguyên VND, không âm.");
  }
  if (!isIsoDate(form.as_of)) {
    errors.push("Ngày hồ sơ (as_of) phải theo dạng YYYY-MM-DD.");
  }
  if (form.items.length > 200) errors.push("Tối đa 200 khoản thu/chi.");
  if (form.goals.length > 50) errors.push("Tối đa 50 mục tiêu.");

  form.items.forEach((item, index) => {
    const n = index + 1;
    if (!Number.isInteger(item.amount_vnd) || item.amount_vnd <= 0) {
      errors.push(`Khoản #${n}: số tiền phải là số nguyên VND lớn hơn 0.`);
    }
    if (!isIsoDate(item.due_date)) {
      errors.push(`Khoản #${n}: ngày đến hạn không hợp lệ.`);
    } else if (isIsoDate(form.as_of) && item.due_date < form.as_of) {
      errors.push(`Khoản #${n}: ngày đến hạn không được trước ngày hồ sơ (${form.as_of}).`);
    }
    if (!item.label.trim()) errors.push(`Khoản #${n}: cần nhập tên khoản.`);
    if (item.recurrence && item.recurrence !== "none" && item.recurrence !== "monthly") {
      errors.push(`Khoản #${n}: lặp định kỳ chỉ nhận "none" hoặc "monthly".`);
    }
  });

  form.goals.forEach((goal, index) => {
    const n = index + 1;
    if (!Number.isInteger(goal.target_vnd) || goal.target_vnd <= 0) {
      errors.push(`Mục tiêu #${n}: số tiền mục tiêu phải là số nguyên VND lớn hơn 0.`);
    }
    if (!Number.isInteger(goal.funded_vnd) || goal.funded_vnd < 0) {
      errors.push(`Mục tiêu #${n}: số đã có phải là số nguyên VND, không âm.`);
    } else if (goal.funded_vnd > goal.target_vnd) {
      errors.push(`Mục tiêu #${n}: số đã có không được vượt số tiền mục tiêu.`);
    }
    if (!isIsoDate(goal.deadline)) errors.push(`Mục tiêu #${n}: hạn chót không hợp lệ.`);
    if (!goal.name.trim()) errors.push(`Mục tiêu #${n}: cần nhập tên mục tiêu.`);
    if (!Number.isInteger(goal.priority) || goal.priority < 1 || goal.priority > 5) {
      errors.push(`Mục tiêu #${n}: độ ưu tiên phải là số nguyên từ 1 đến 5.`);
    }
  });

  return errors;
}

// ---------------------------------------------------------------------------
// Diff between the currently-loaded profile and a draft's preview, for the
// "hiển thị preview và thay đổi dự kiến" step (F03.3) before the user taps
// Xác nhận.
// ---------------------------------------------------------------------------

export interface ScalarDiff<T> {
  from: T;
  to: T;
}

export interface ProfileDiff {
  balance: ScalarDiff<number> | null;
  reserve: ScalarDiff<number> | null;
  asOf: ScalarDiff<string> | null;
  itemsAdded: CashflowItemInput[];
  itemsRemoved: CashflowItemInput[];
  goalsAdded: GoalInput[];
  goalsRemoved: GoalInput[];
}

/** Stable stringify independent of key order, so comparing two objects that
 * were built through different code paths (user-typed vs. server-echoed
 * defaults) doesn't spuriously count as a change. */
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") {
    const obj = value as Record<string, unknown>;
    return `{${Object.keys(obj)
      .sort()
      .map((key) => `${key}:${canonical(obj[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value);
}

function listDiff<T>(before: T[], after: T[]): { added: T[]; removed: T[] } {
  const beforeKeys = before.map(canonical);
  const afterKeys = after.map(canonical);
  const removed: T[] = [];
  const unmatchedAfter = [...afterKeys];
  before.forEach((entry, i) => {
    const idx = unmatchedAfter.indexOf(beforeKeys[i]);
    if (idx === -1) removed.push(entry);
    else unmatchedAfter[idx] = "\0matched";
  });
  const unmatchedBefore = [...beforeKeys];
  const added: T[] = [];
  after.forEach((entry, i) => {
    const idx = unmatchedBefore.indexOf(afterKeys[i]);
    if (idx === -1) added.push(entry);
    else unmatchedBefore[idx] = "\0matched";
  });
  return { added, removed };
}

export function diffProfile(profile: Profile, preview: ProfilePreview): ProfileDiff {
  const items = listDiff(profile.items, preview.items);
  const goals = listDiff(profile.goals, preview.goals);
  return {
    balance:
      profile.balance_vnd !== preview.balance_vnd ? { from: profile.balance_vnd, to: preview.balance_vnd } : null,
    reserve:
      profile.reserve_vnd !== preview.reserve_vnd ? { from: profile.reserve_vnd, to: preview.reserve_vnd } : null,
    asOf: profile.as_of !== preview.as_of ? { from: profile.as_of, to: preview.as_of } : null,
    itemsAdded: items.added,
    itemsRemoved: items.removed,
    goalsAdded: goals.added,
    goalsRemoved: goals.removed,
  };
}

// ---------------------------------------------------------------------------
// Draft lifecycle (F03.3/F03.4): submit -> preview -> explicit confirm/cancel
// ---------------------------------------------------------------------------

export interface PendingProfileDraft {
  draftId: string;
  /** Generated once with crypto.randomUUID() per F03.3 and kept stable
   * across retries of the same draft (including a reload of this tab). */
  idempotencyKey: string;
  baseSnapshotId: string;
  baseVersion: number;
  preview: ProfilePreview;
}

const DRAFT_STORAGE_KEY = "fintwin.profileDraft";

function readStoredDraft(): PendingProfileDraft | null {
  try {
    const raw = sessionStorage.getItem(DRAFT_STORAGE_KEY);
    if (!raw) return null;
    const value: unknown = JSON.parse(raw);
    if (value && typeof value === "object" && "draftId" in value && "idempotencyKey" in value) {
      return value as PendingProfileDraft;
    }
    return null;
  } catch {
    return null;
  }
}

function writeStoredDraft(draft: PendingProfileDraft | null): void {
  try {
    if (draft) sessionStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(draft));
    else sessionStorage.removeItem(DRAFT_STORAGE_KEY);
  } catch {
    // Storage can throw in locked-down browser contexts; in-memory state
    // still works for the current render, it just won't survive a reload.
  }
}

export interface ProfileEditorState {
  form: ProfileFormValues;
  setForm: (updater: (prev: ProfileFormValues) => ProfileFormValues) => void;
  resetForm: () => void;
  clientErrors: string[];
  pendingDraft: PendingProfileDraft | null;
  submitting: boolean;
  confirming: boolean;
  serverError: string;
  submitDraft: () => Promise<void>;
  confirmDraft: () => Promise<void>;
  cancelDraft: () => void;
}

export interface ProfileEditorCallbacks {
  /** Called once the receipt for a confirmed draft comes back, so the
   * caller can drop any UI card tied to the old snapshot id (F03.4). */
  onCommitted: (receipt: Receipt) => void;
  /** Called after a successful commit, and also after a stale/missing-draft
   * conflict, so the caller re-reads GET /profile (and /plans) instead of
   * this module ever patching local state by hand. */
  refetch: () => void;
}

/**
 * Owns the whole-profile draft/confirm flow (F03.2-F03.4): a local editable
 * form seeded from the current `Profile`, `submitDraft()` -> `POST
 * /profile/drafts` (never changes `GET /profile`), and `confirmDraft()` ->
 * `POST /profile/drafts/{id}/confirm` with a stable Idempotency-Key, only
 * ever triggered by an explicit UI action — never by this hook on its own,
 * and never from voice/model text (AGENTS.md).
 */
export function useProfileDraft(
  token: string | null,
  profile: Profile | null,
  callbacks: ProfileEditorCallbacks,
): ProfileEditorState {
  const [form, setFormState] = useState<ProfileFormValues>(() => (profile ? formFromProfile(profile) : emptyForm()));
  const [pendingDraft, setPendingDraft] = useState<PendingProfileDraft | null>(readStoredDraft);
  const [submitting, setSubmitting] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [serverError, setServerError] = useState("");
  const syncedKeyRef = useRef<string | null>(null);

  // Re-seed the form whenever the server's current snapshot/version changes
  // (e.g. right after a commit + refetch) and there's no pending draft to
  // preserve — but never clobber in-progress edits on an unrelated re-render
  // of the same snapshot/version.
  useEffect(() => {
    if (!profile || pendingDraft) return;
    const key = `${profile.snapshot_id}:${profile.version}`;
    if (syncedKeyRef.current === key) return;
    syncedKeyRef.current = key;
    setFormState(formFromProfile(profile));
  }, [profile, pendingDraft]);

  const setForm = useCallback((updater: (prev: ProfileFormValues) => ProfileFormValues) => {
    setFormState(updater);
  }, []);

  const resetForm = useCallback(() => {
    if (profile) setFormState(formFromProfile(profile));
  }, [profile]);

  const clientErrors = validateProfileForm(form);

  const submitDraft = useCallback(async () => {
    if (!token || !profile || submitting) return;
    if (validateProfileForm(form).length > 0) return;
    setSubmitting(true);
    setServerError("");
    try {
      const response = await api.createProfileDraft(token, {
        balance_vnd: form.balance_vnd,
        reserve_vnd: form.reserve_vnd,
        as_of: form.as_of,
        items: form.items,
        goals: form.goals,
        base_snapshot_id: profile.snapshot_id,
        base_version: profile.version,
      });
      const stored: PendingProfileDraft = {
        draftId: response.draft_id,
        idempotencyKey: crypto.randomUUID(),
        baseSnapshotId: response.base_snapshot_id,
        baseVersion: response.base_version,
        preview: response.preview,
      };
      writeStoredDraft(stored);
      setPendingDraft(stored);
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "conflict") {
        setServerError("Hồ sơ đã thay đổi ở nơi khác. Đang tải lại hồ sơ hiện tại trước khi bạn sửa lại.");
        callbacks.refetch();
      } else if (cause instanceof ApiError && cause.detail) {
        setServerError(cause.detail);
      } else {
        setServerError("Không tạo được bản nháp. Hãy thử lại.");
      }
    } finally {
      setSubmitting(false);
    }
  }, [token, profile, submitting, form, callbacks]);

  const confirmDraft = useCallback(async () => {
    if (!token || !pendingDraft || confirming) return;
    setConfirming(true);
    setServerError("");
    try {
      const receipt = await api.confirmProfileDraft(token, pendingDraft.draftId, pendingDraft.idempotencyKey);
      writeStoredDraft(null);
      setPendingDraft(null);
      callbacks.onCommitted(receipt);
      callbacks.refetch();
    } catch (cause) {
      if (cause instanceof ApiError && (cause.code === "conflict" || cause.code === "not_found")) {
        writeStoredDraft(null);
        setPendingDraft(null);
        setServerError(
          cause.code === "conflict"
            ? "Bản nháp đã cũ (hồ sơ vừa đổi ở nơi khác). Hãy sửa lại và tạo bản nháp mới."
            : "Không tìm thấy bản nháp (có thể đã hết hạn). Hãy tạo bản nháp mới.",
        );
        callbacks.refetch();
      } else {
        // Leave the draft pending: the Idempotency-Key is stable, so tapping
        // Xác nhận again safely replays the same request instead of
        // double-applying it.
        setServerError("Không xác nhận được lúc này. Hãy thử lại — hệ thống sẽ dùng lại cùng mã xác nhận.");
      }
    } finally {
      setConfirming(false);
    }
  }, [token, pendingDraft, confirming, callbacks]);

  const cancelDraft = useCallback(() => {
    // AGENTS.md / F03.3: "Hủy" never writes anything — no network call here.
    writeStoredDraft(null);
    setPendingDraft(null);
    setServerError("");
  }, []);

  return {
    form,
    setForm,
    resetForm,
    clientErrors,
    pendingDraft,
    submitting,
    confirming,
    serverError,
    submitDraft,
    confirmDraft,
    cancelDraft,
  };
}
