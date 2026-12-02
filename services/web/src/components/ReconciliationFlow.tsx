import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import type {
  Profile,
  ReconciliationDraftRequest,
  ReconciliationDraftResponse,
  ReconciliationEntryInput,
  ReconciliationPreview,
  ReconciliationReceipt,
  ReconciliationTotals,
  Session,
} from "../api";

const STORAGE_KEY_PREFIX = "fintwin.reconciliationDraft.";
const INCOME_CATEGORIES = ["salary", "freelance", "allowance"] as const;
const EXPENSE_CATEGORIES = [
  "housing",
  "food",
  "utilities",
  "transport",
  "family_support",
  "education",
  "lifestyle",
  "medical",
  "shopping",
] as const;
const CATEGORY_LABELS: Record<string, string> = {
  salary: "Lương",
  freelance: "Làm thêm",
  allowance: "Trợ cấp",
  housing: "Nhà ở",
  food: "Ăn uống",
  utilities: "Điện nước",
  transport: "Đi lại",
  family_support: "Gia đình",
  education: "Giáo dục",
  lifestyle: "Sinh hoạt",
  medical: "Y tế",
  shopping: "Mua sắm",
};
const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

interface FormEntry {
  entry_id: string;
  direction: "income" | "expense";
  amount: string;
  category: string;
}

interface PendingReconciliationDraft {
  sessionId: string;
  idempotencyKey: string;
  attempted: boolean;
  draft: ReconciliationDraftResponse;
  entries: ReconciliationEntryInput[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isInteger(value: unknown, minimum = 0): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= minimum;
}

function isTotals(value: unknown): value is ReconciliationTotals {
  return (
    isRecord(value) &&
    isInteger(value.income_vnd) &&
    Number.isSafeInteger(value.expense_vnd) &&
    Number.isSafeInteger(value.net_vnd)
  );
}

function isPreview(value: unknown): value is ReconciliationPreview {
  return (
    isRecord(value) &&
    typeof value.transaction_date === "string" &&
    (value.planned === null || isTotals(value.planned)) &&
    isTotals(value.actual) &&
    isTotals(value.projected_actual) &&
    (value.variance === null || isTotals(value.variance))
  );
}

function isEntry(value: unknown): value is ReconciliationEntryInput {
  return (
    isRecord(value) &&
    typeof value.entry_id === "string" &&
    /^[0-9a-f-]{36}$/i.test(value.entry_id) &&
    (value.direction === "income" || value.direction === "expense") &&
    isInteger(value.amount_vnd, 1) &&
    typeof value.category === "string" &&
    (value.direction === "income" ? INCOME_CATEGORIES : EXPENSE_CATEGORIES).includes(value.category as never)
  );
}

function isDraft(value: unknown): value is ReconciliationDraftResponse {
  return (
    isRecord(value) &&
    typeof value.draft_id === "string" &&
    value.status === "pending" &&
    typeof value.base_snapshot_id === "string" &&
    isInteger(value.base_version, 1) &&
    isPreview(value.preview)
  );
}

function isReceipt(value: unknown): value is ReconciliationReceipt {
  return (
    isRecord(value) &&
    typeof value.draft_id === "string" &&
    value.status === "committed" &&
    isInteger(value.version, 1) &&
    Array.isArray(value.transaction_ids) &&
    value.transaction_ids.every((id) => typeof id === "string") &&
    isInteger(value.transaction_count, 1) &&
    typeof value.committed_at === "string"
  );
}

function storageKey(sessionId: string): string {
  return STORAGE_KEY_PREFIX + sessionId;
}

function readPending(sessionId: string | null): PendingReconciliationDraft | null {
  if (!sessionId) return null;
  try {
    const raw = sessionStorage.getItem(storageKey(sessionId));
    if (!raw) return null;
    const candidate: unknown = JSON.parse(raw);
    if (
      isRecord(candidate) &&
      candidate.sessionId === sessionId &&
      typeof candidate.idempotencyKey === "string" &&
      candidate.idempotencyKey.length > 0 &&
      typeof candidate.attempted === "boolean" &&
      isDraft(candidate.draft) &&
      Array.isArray(candidate.entries) &&
      candidate.entries.length > 0 &&
      candidate.entries.every(isEntry)
    ) {
      return candidate as unknown as PendingReconciliationDraft;
    }
  } catch {
    // Invalid tab storage is discarded below.
  }
  sessionStorage.removeItem(storageKey(sessionId));
  return null;
}

function savePending(value: PendingReconciliationDraft): void {
  try {
    sessionStorage.setItem(storageKey(value.sessionId), JSON.stringify(value));
  } catch {
    // The in-memory draft remains available for this tab.
  }
}

function removePending(sessionId: string): void {
  try {
    sessionStorage.removeItem(storageKey(sessionId));
  } catch {
    // The component still clears its in-memory state.
  }
}

function parsePositiveInteger(value: string): number | null {
  if (!/^\d+$/.test(value)) return null;
  const amount = Number(value);
  return Number.isSafeInteger(amount) && amount > 0 ? amount : null;
}

function newEntry(): FormEntry {
  return { entry_id: crypto.randomUUID(), direction: "expense", amount: "", category: "food" };
}

interface ReconciliationFlowProps {
  initiallyOpen?: boolean;
  token: string | null;
  session: Session | null;
  profile: Profile | null;
  refetch: () => void;
}

/** Reconcile a bounded historical day using structured rows, a server preview, and explicit confirmation. */
export default function ReconciliationFlow({ token, session, profile, refetch, initiallyOpen = false }: ReconciliationFlowProps) {
  const [date, setDate] = useState(session?.history_end ?? "");
  const [entries, setEntries] = useState<FormEntry[]>([newEntry()]);
  const [pending, setPending] = useState<PendingReconciliationDraft | null>(() => readPending(session?.session_id ?? null));
  const [receiptState, setReceiptState] = useState<{ sessionId: string; receipt: ReconciliationReceipt } | null>(null);
  const [creating, setCreating] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState("");
  const contextRef = useRef({ sessionId: session?.session_id ?? null, snapshotId: profile?.snapshot_id ?? null, version: profile?.version ?? null });
  contextRef.current = {
    sessionId: session?.session_id ?? null,
    snapshotId: profile?.snapshot_id ?? null,
    version: profile?.version ?? null,
  };

  useEffect(() => {
    setPending(readPending(session?.session_id ?? null));
    setReceiptState(null);
    setDate(session?.history_end ?? "");
    setEntries([newEntry()]);
    setError("");
  }, [session?.session_id, session?.history_end]);

  useEffect(() => {
    if (!pending || !session || !profile || pending.sessionId !== session.session_id) return;
    if (
      !pending.attempted &&
      (pending.draft.base_snapshot_id !== profile.snapshot_id || pending.draft.base_version !== profile.version)
    ) {
      removePending(pending.sessionId);
      setPending(null);
      setError("Bản nháp đối soát đã cũ nên bị xóa. Hãy tạo lại từ hồ sơ hiện tại.");
      refetch();
    }
  }, [pending, session, profile, refetch]);

  if (!session || !profile || !token) return null;

  const activeSession = session;
  const activeProfile = profile;
  const activeToken = token;
  const receipt = receiptState?.sessionId === activeSession.session_id ? receiptState.receipt : null;
  const hasHistoryRange = Boolean(session.history_start && session.history_end);
  const pendingIsCurrent = Boolean(
    pending &&
      pending.sessionId === activeSession.session_id &&
      (pending.attempted ||
        (pending.draft.base_snapshot_id === activeProfile.snapshot_id && pending.draft.base_version === activeProfile.version)),
  );

  function updateEntry(entryId: string, update: Partial<FormEntry>) {
    setEntries((current) => current.map((entry) => (entry.entry_id === entryId ? { ...entry, ...update } : entry)));
  }

  function updateDirection(entry: FormEntry, direction: "income" | "expense") {
    updateEntry(entry.entry_id, {
      direction,
      category: direction === "income" ? "salary" : "food",
    });
  }

  async function createPreview() {
    if (creating || pending || !hasHistoryRange) return;
    const amounts = entries.map((entry) => parsePositiveInteger(entry.amount));
    if (amounts.some((amount) => amount === null)) {
      setError("Nhập số tiền nguyên VND lớn hơn 0 cho từng dòng.");
      return;
    }
    if (!date || date < (activeSession.history_start ?? "") || date > (activeSession.history_end ?? "")) {
      setError("Chọn ngày nằm trong kỳ lịch sử hiển thị.");
      return;
    }
    const requestEntries: ReconciliationEntryInput[] = entries.map((entry, index) => ({
      entry_id: entry.entry_id,
      direction: entry.direction,
      amount_vnd: amounts[index] as number,
      category: entry.category,
    }));
    const body: ReconciliationDraftRequest = {
      base_snapshot_id: activeProfile.snapshot_id,
      base_version: activeProfile.version,
      transaction_date: date,
      entries: requestEntries,
    };
    const started = {
      sessionId: activeSession.session_id,
      snapshotId: activeProfile.snapshot_id,
      version: activeProfile.version,
    };
    setCreating(true);
    setError("");
    try {
      const response = await api.createReconciliationDraft(activeToken, body);
      const current = contextRef.current;
      if (
        current.sessionId !== started.sessionId ||
        current.snapshotId !== started.snapshotId ||
        current.version !== started.version ||
        !isDraft(response) ||
        response.base_snapshot_id !== started.snapshotId ||
        response.base_version !== started.version
      ) {
        refetch();
        setError("Hồ sơ đã thay đổi trước khi bản xem trước hiển thị. Hãy tải lại và đối soát lại.");
        return;
      }
      const next: PendingReconciliationDraft = {
        sessionId: started.sessionId,
        idempotencyKey: crypto.randomUUID(),
        attempted: false,
        draft: response,
        entries: requestEntries,
      };
      savePending(next);
      setPending(next);
    } catch (cause) {
      const current = contextRef.current;
      if (current.sessionId !== started.sessionId || current.snapshotId !== started.snapshotId || current.version !== started.version) return;
      if (cause instanceof ApiError && cause.code === "conflict") {
        setError("Hồ sơ hoặc dòng đối soát đã thay đổi. Tải lại rồi tạo bản xem trước mới.");
        refetch();
      } else if (cause instanceof ApiError && cause.code === "invalid") {
        setError("Ngày, danh mục hoặc số tiền chưa hợp lệ. Hãy kiểm tra các trường rồi thử lại.");
      } else {
        setError("Không lập được bản xem trước đối soát. Hãy kiểm tra kết nối rồi thử lại.");
      }
    } finally {
      if (contextRef.current.sessionId === started.sessionId) setCreating(false);
    }
  }

  async function confirmPreview() {
    if (!pending || pending.sessionId !== activeSession.session_id || confirming) return;
    if (
      !pending.attempted &&
      (pending.draft.base_snapshot_id !== activeProfile.snapshot_id || pending.draft.base_version !== activeProfile.version)
    ) {
      removePending(activeSession.session_id);
      setPending(null);
      setError("Hồ sơ đã thay đổi. Bản xem trước cũ đã bị bỏ; hãy tải lại rồi tạo lại.");
      refetch();
      return;
    }
    const attempted = { ...pending, attempted: true };
    savePending(attempted);
    setPending(attempted);
    const startedSessionId = activeSession.session_id;
    setConfirming(true);
    setError("");
    try {
      const response = await api.confirmReconciliationDraft(activeToken, attempted.draft.draft_id, attempted.idempotencyKey);
      if (contextRef.current.sessionId !== startedSessionId) {
        removePending(startedSessionId);
        return;
      }
      if (!isReceipt(response) || response.draft_id !== attempted.draft.draft_id) {
        setError("Chưa nhận được xác nhận hợp lệ. Bạn có thể thử lại an toàn.");
        return;
      }
      removePending(startedSessionId);
      setPending(null);
      setReceiptState({ sessionId: startedSessionId, receipt: response });
      refetch();
    } catch (cause) {
      if (contextRef.current.sessionId !== startedSessionId) return;
      if (cause instanceof ApiError && (cause.code === "conflict" || cause.code === "not_found")) {
        removePending(startedSessionId);
        setPending(null);
        setError(
          cause.code === "conflict"
            ? "Bản đối soát đã cũ hoặc một dòng đã được xác nhận. Hãy tải lại trước khi thử lại."
            : "Không tìm thấy bản nháp đối soát. Hãy tạo lại bản xem trước.",
        );
        refetch();
      } else {
        setError("Chưa nhận được xác nhận. Bạn có thể thử lại mà không ghi trùng giao dịch.");
      }
    } finally {
      if (contextRef.current.sessionId === startedSessionId) setConfirming(false);
    }
  }

  function cancelPreview() {
    if (pending) removePending(pending.sessionId);
    setPending(null);
    setError("");
  }

  return (
    <section className="panel workspace-card reconciliation-flow" aria-label="Đối soát giao dịch">
      <details open={initiallyOpen}>
        <summary>Đối soát giao dịch trong dữ liệu demo</summary>
        <p>Thêm các dòng thu chi cho một ngày lịch sử, xem tác động dự kiến rồi xác nhận để lưu vào sổ giao dịch.</p>
        {!pendingIsCurrent ? (
          <>
            {!hasHistoryRange ? (
              <p role="alert">Phiên này không có khoảng ngày lịch sử để đối soát.</p>
            ) : (
              <>
                <label className="bill-field" htmlFor="reconciliation-date">
                  Ngày đối soát
                  <input
                    id="reconciliation-date"
                    type="date"
                    min={activeSession.history_start ?? undefined}
                    max={activeSession.history_end ?? undefined}
                    value={date}
                    disabled={creating}
                    onChange={(event) => setDate(event.target.value)}
                  />
                </label>
                <div className="reconciliation-entry-list" aria-label="Dòng giao dịch để đối soát">
                  {entries.map((entry, index) => {
                    const categories = entry.direction === "income" ? INCOME_CATEGORIES : EXPENSE_CATEGORIES;
                    return (
                      <fieldset className="bill-item" key={entry.entry_id}>
                        <legend>Dòng {index + 1}</legend>
                        <label className="bill-field">
                          Loại
                          <select
                            aria-label={`Loại dòng ${index + 1}`}
                            value={entry.direction}
                            disabled={creating}
                            onChange={(event) => updateDirection(entry, event.target.value as "income" | "expense")}
                          >
                            <option value="expense">Chi</option>
                            <option value="income">Thu</option>
                          </select>
                        </label>
                        <label className="bill-field">
                          Danh mục
                          <select
                            aria-label={`Danh mục dòng ${index + 1}`}
                            value={entry.category}
                            disabled={creating}
                            onChange={(event) => updateEntry(entry.entry_id, { category: event.target.value })}
                          >
                            {categories.map((category) => <option key={category} value={category}>{CATEGORY_LABELS[category]}</option>)}
                          </select>
                        </label>
                        <label className="bill-field">
                          Số tiền (VND nguyên)
                          <input
                            aria-label={`Số tiền dòng ${index + 1}`}
                            inputMode="numeric"
                            pattern="[0-9]*"
                            value={entry.amount}
                            disabled={creating}
                            onChange={(event) => updateEntry(entry.entry_id, { amount: event.target.value })}
                          />
                        </label>
                        {entries.length > 1 && (
                          <button
                            type="button"
                            className="button-secondary"
                            disabled={creating}
                            onClick={() => setEntries((current) => current.filter((candidate) => candidate.entry_id !== entry.entry_id))}
                          >
                            Xóa dòng {index + 1}
                          </button>
                        )}
                      </fieldset>
                    );
                  })}
                </div>
                <div className="bill-actions">
                  <button type="button" className="button-secondary" disabled={creating || entries.length >= 50} onClick={() => setEntries((current) => [...current, newEntry()])}>
                    Thêm dòng
                  </button>
                  <button type="button" disabled={creating} onClick={() => void createPreview()}>
                    {creating ? "Đang lập bản xem trước…" : "Xem trước đối soát"}
                  </button>
                </div>
              </>
            )}
          </>
        ) : pending ? (
          <ReconciliationPreviewCard
            draft={pending.draft}
            entries={pending.entries}
            confirming={confirming}
            retry={pending.attempted || Boolean(error)}
            error={error}
            onCancel={cancelPreview}
            onConfirm={() => void confirmPreview()}
          />
        ) : null}
        {error && !pendingIsCurrent && <p role="alert" className="error">{error}</p>}
        {receipt && (
          <div role="status" aria-live="polite" className="bill-receipt">
            <h4>Đã lưu các dòng đối soát</h4>
            <p>{receipt.transaction_count} giao dịch đã được thêm. Dữ liệu hồ sơ đang được tải lại.</p>
          </div>
        )}
      </details>
    </section>
  );
}

interface ReconciliationPreviewCardProps {
  draft: ReconciliationDraftResponse;
  entries: ReconciliationEntryInput[];
  confirming: boolean;
  retry: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: () => void;
}

function ReconciliationPreviewCard({ draft, entries, confirming, retry, error, onCancel, onConfirm }: ReconciliationPreviewCardProps) {
  const { preview } = draft;
  return (
    <div className="reconciliation-preview" aria-labelledby="reconciliation-preview-title">
      <div className="panel-head">
        <h3 id="reconciliation-preview-title">Xem trước đối soát · {preview.transaction_date}</h3>
      </div>
      <h4>Các dòng sẽ được ghi</h4>
      <ul className="bill-share-list">
        {entries.map((entry, index) => (
          <li key={entry.entry_id}>
            <span>{entry.direction === "income" ? "Thu" : "Chi"} · {CATEGORY_LABELS[entry.category] ?? entry.category}</span>
            <strong>{vnd(entry.amount_vnd)}</strong>
          </li>
        ))}
      </ul>
      <div className="metrics">
        <TotalsCard title="Hiện ghi nhận" totals={preview.actual} />
        <TotalsCard title="Sau đối soát" totals={preview.projected_actual} />
      </div>
      {preview.planned === null ? (
        <p className="bill-help">Không có kế hoạch tại ngày này.</p>
      ) : (
        <div className="metrics">
          <TotalsCard title="Kế hoạch" totals={preview.planned} />
          {preview.variance && <TotalsCard title="Chênh lệch dự kiến" totals={preview.variance} />}
        </div>
      )}
      <p className="bill-help">Xác nhận sẽ thêm các giao dịch vào sổ giả lập và làm mới hồ sơ. Thao tác này không gửi dữ liệu tới ngân hàng.</p>
      {error && <p role="alert" className="error">{error}</p>}
      <div className="bill-actions">
        <button type="button" className="button-secondary" disabled={confirming} onClick={onCancel}>Hủy bản xem trước</button>
        <button type="button" disabled={confirming} aria-busy={confirming} onClick={onConfirm}>
          {confirming ? "Đang xác nhận…" : retry ? "Thử xác nhận lại" : "Xác nhận đối soát"}
        </button>
      </div>
    </div>
  );
}

function TotalsCard({ title, totals }: { title: string; totals: ReconciliationTotals }) {
  return (
    <div>
      <span>{title}</span>
      <strong>Thu {vnd(totals.income_vnd)} · Chi {vnd(totals.expense_vnd)}</strong>
      <small>Ròng {vnd(totals.net_vnd)}</small>
    </div>
  );
}
