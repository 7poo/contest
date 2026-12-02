import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import type {
  BillEligibleExpense,
  BillSplitDraftRequest,
  BillSplitDraftResponse,
  BillSplitPreview,
  BillSplitReceipt,
  Profile,
  Session,
} from "../api";
import {
  DEMO_PEOPLE,
  DEMO_RELATIONSHIP_GROUP,
  initialParticipants,
  personForProfile,
  personName,
} from "../demo/people";

const STORAGE_KEY_PREFIX = "fintwin.billDraft.";
const MAX_PARTICIPANTS = DEMO_PEOPLE.length;
const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";

interface BillFormParticipant {
  id: string;
}

interface BillFormItem {
  id: string;
  name?: string;
  amount: string;
  owners: string[];
}

interface PendingBillDraft {
  sessionId: string;
  idempotencyKey: string;
  /** Set before sending confirm, so an unknown network outcome can be replayed after a version bump/reload. */
  attempted: boolean;
  draft: BillSplitDraftResponse;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isInteger(value: unknown, min = 0): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min;
}

function isBillPreview(value: unknown): value is BillSplitPreview {
  if (!isRecord(value)) return false;
  if (
    typeof value.source_transaction_id !== "string" ||
    typeof value.source_transaction_date !== "string" ||
    typeof value.source_category !== "string" ||
    !isInteger(value.total_vnd, 1) ||
    typeof value.payer_participant_id !== "string" ||
    !isInteger(value.payer_share_vnd) ||
    !isInteger(value.receivable_vnd, 1) ||
    value.cash_movement_added !== false ||
    !Array.isArray(value.participants) ||
    !Array.isArray(value.items)
  ) {
    return false;
  }
  const validShare = (share: unknown) =>
    isRecord(share) && typeof share.participant_id === "string" && isInteger(share.share_vnd);
  return (
    value.participants.every(validShare) &&
    value.items.every(
      (item) =>
        isRecord(item) &&
        typeof item.item_id === "string" &&
        isInteger(item.amount_vnd, 1) &&
        Array.isArray(item.shares) &&
        item.shares.every(validShare),
    )
  );
}

function isBillSplitDraftResponse(value: unknown): value is BillSplitDraftResponse {
  return (
    isRecord(value) &&
    typeof value.bill_draft_id === "string" &&
    value.status === "pending" &&
    typeof value.base_snapshot_id === "string" &&
    isInteger(value.base_version, 1) &&
    isBillPreview(value.preview)
  );
}

function isBillSplitReceipt(value: unknown): value is BillSplitReceipt {
  return (
    isRecord(value) &&
    typeof value.bill_draft_id === "string" &&
    value.status === "committed" &&
    isInteger(value.version, 1) &&
    typeof value.source_transaction_id === "string" &&
    typeof value.receivable_id === "string" &&
    isInteger(value.total_vnd, 1) &&
    isInteger(value.payer_share_vnd) &&
    isInteger(value.receivable_vnd, 1) &&
    value.cash_movement_added === false &&
    Array.isArray(value.participants) &&
    value.participants.every(
      (share) => isRecord(share) && typeof share.participant_id === "string" && isInteger(share.share_vnd),
    ) &&
    Array.isArray(value.items) &&
    typeof value.committed_at === "string"
  );
}

function storageKey(sessionId: string): string {
  return STORAGE_KEY_PREFIX + sessionId;
}

function readPendingDraft(sessionId: string | null): PendingBillDraft | null {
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
      isBillSplitDraftResponse(candidate.draft)
    ) {
      return candidate as unknown as PendingBillDraft;
    }
  } catch {
    // Invalid tab storage is discarded below; no storage value is trusted as a receipt.
  }
  sessionStorage.removeItem(storageKey(sessionId));
  return null;
}

function savePendingDraft(value: PendingBillDraft): void {
  try {
    sessionStorage.setItem(storageKey(value.sessionId), JSON.stringify(value));
  } catch {
    // The draft remains usable in memory if session storage is unavailable.
  }
}

function removePendingDraft(sessionId: string): void {
  try {
    sessionStorage.removeItem(storageKey(sessionId));
  } catch {
    // The in-memory state is still cleared if storage is unavailable.
  }
}

function parsePositiveInteger(value: string): number | null {
  if (!/^\d+$/.test(value)) return null;
  const amount = Number(value);
  return Number.isSafeInteger(amount) && amount > 0 ? amount : null;
}

const BILL_IMAGE_PROVIDER_ERRORS = new Map([
  ["Không tìm thấy món nào trong ảnh. Hãy chụp rõ hóa đơn hoặc nhập thủ công.", "Không tìm thấy món nào trong ảnh. Hãy chụp rõ hóa đơn hoặc nhập thủ công."],
  ["DeepSeek không chấp nhận ảnh. Hãy thử ảnh JPEG hoặc PNG rõ nét, dung lượng nhỏ hơn.", "Không đọc được ảnh này. Hãy thử ảnh JPG hoặc PNG rõ nét hơn."],
  ["DeepSeek từ chối xác thực. Hãy kiểm tra khóa API trên máy chủ.", "Dịch vụ đọc ảnh chưa sẵn sàng. Vui lòng thử lại sau."],
  ["Tài khoản DeepSeek không đủ số dư. Hãy kiểm tra số dư API.", "Dịch vụ đọc ảnh tạm thời chưa khả dụng. Vui lòng thử lại sau."],
  ["DeepSeek đang giới hạn lượt yêu cầu. Hãy chờ một lát rồi thử lại.", "Có quá nhiều yêu cầu đọc ảnh. Hãy chờ một lát rồi thử lại."],
  ["DeepSeek đang gặp sự cố. Hãy thử lại sau hoặc nhập thủ công.", "Dịch vụ đọc ảnh đang gặp sự cố. Hãy thử lại sau hoặc nhập thủ công."],
  ["Máy chủ không kết nối được DeepSeek. Hãy kiểm tra mạng rồi thử lại.", "Không kết nối được dịch vụ đọc ảnh. Hãy kiểm tra mạng rồi thử lại."],
]);

function billImageError(cause: unknown): string {
  if (!(cause instanceof ApiError)) return "Không đọc được ảnh. Hãy thử lại hoặc nhập thủ công.";
  if (cause.status === 502 && cause.detail && BILL_IMAGE_PROVIDER_ERRORS.has(cause.detail)) return BILL_IMAGE_PROVIDER_ERRORS.get(cause.detail)!;
  if (cause.status === 502 || cause.status === 503) return "Dịch vụ đọc ảnh tạm thời chưa khả dụng. Hãy thử lại sau hoặc nhập thủ công.";
  if (cause.status === 413) return "Ảnh quá lớn. Hãy chọn ảnh không quá 5 MB.";
  if (cause.status === 422) return "Ảnh không hợp lệ hoặc quá lớn về kích thước. Hãy chọn ảnh khác.";
  if (cause.status === 429) return "Đã gửi quá nhiều yêu cầu. Hãy chờ một lát rồi thử lại.";
  if (cause.status === 404) return "Dịch vụ đọc ảnh tạm thời chưa khả dụng. Hãy thử lại sau.";
  if (cause.code === "timeout" || cause.code === "network_error") return "Không kết nối được máy chủ hoặc yêu cầu quá lâu. Hãy kiểm tra kết nối rồi thử lại.";
  return "Không đọc được ảnh. Hãy thử lại hoặc nhập thủ công.";
}

function formatExpense(expense: BillEligibleExpense): string {
  return `${expense.transaction_date} · ${expense.category} · ${vnd(expense.amount_vnd)}`;
}

interface BillSplitFlowProps {
  token: string | null;
  session: Session | null;
  profile: Profile | null;
  refetch: () => void;
}

/** Structured split for an existing ordinary expense. Writes stay behind a visible preview and a separate confirmation click. */
export default function BillSplitFlow({ token, session, profile, refetch }: BillSplitFlowProps) {
  const [expenses, setExpenses] = useState<BillEligibleExpense[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [imageFile, setImageFile] = useState<File | null>(null);
  const [readingImage, setReadingImage] = useState(false);
  const [imageNotice, setImageNotice] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState<PendingBillDraft | null>(() => readPendingDraft(session?.session_id ?? null));
  const [receiptState, setReceiptState] = useState<{
    receipt: BillSplitReceipt;
    sessionId: string;
    snapshotId: string;
    payerId: string;
  } | null>(null);
  const [selectedSourceId, setSelectedSourceId] = useState("");
  const [participants, setParticipants] = useState<BillFormParticipant[]>(() =>
    initialParticipants(session?.profile_id).map((id) => ({ id })),
  );
  const [payerId, setPayerId] = useState(() => personForProfile(session?.profile_id).participantId);
  const [items, setItems] = useState<BillFormItem[]>([
    { id: "item_1", amount: "", owners: initialParticipants(session?.profile_id) },
  ]);
  const contextRef = useRef({ sessionId: session?.session_id ?? null, snapshotId: profile?.snapshot_id ?? null, version: profile?.version ?? null });
  const loadGenerationRef = useRef(0);
  const nextItemSequenceRef = useRef(1);
  const imageGenerationRef = useRef(0);
  contextRef.current = {
    sessionId: session?.session_id ?? null,
    snapshotId: profile?.snapshot_id ?? null,
    version: profile?.version ?? null,
  };

  const currentReceipt =
    receiptState && receiptState.sessionId === session?.session_id
      ? receiptState.receipt
      : null;

  const refreshEligibleExpenses = useCallback(async () => {
    if (!token || !session || !profile || session.ledger_variant !== "expanded") return;
    const generation = ++loadGenerationRef.current;
    setLoading(true);
    setError("");
    try {
      const response = await api.getBillEligibleExpenses(token);
      const current = contextRef.current;
      if (generation !== loadGenerationRef.current ||
        current.sessionId !== session.session_id ||
        current.snapshotId !== profile.snapshot_id ||
        current.version !== profile.version
      ) {
        return;
      }
      if (generation !== loadGenerationRef.current) return;
      if (response.snapshot_id !== profile.snapshot_id || response.version !== profile.version) {
        setExpenses([]);
        setError("Hồ sơ đã thay đổi. Đang tải lại trước khi tiếp tục.");
        refetch();
        return;
      }
      setExpenses(
        response.expenses.filter(
          (expense) =>
            typeof expense.transaction_id === "string" &&
            /^\d{4}-\d{2}-\d{2}$/.test(expense.transaction_date) &&
            typeof expense.category === "string" &&
            isInteger(expense.amount_vnd, 1),
        ),
      );
    } catch (cause) {
      if (generation !== loadGenerationRef.current) return;
      if (cause instanceof ApiError && cause.code === "not_found") {
        setExpenses([]);
        setError("Danh sách giao dịch chia hóa đơn hiện không khả dụng.");
      } else if (cause instanceof ApiError && cause.code === "invalid") {
        setExpenses([]);
        setError("Phiên này không có sổ giao dịch mở rộng để chia hóa đơn.");
      } else {
        setExpenses([]);
        setError("Không tải được các khoản chi đủ điều kiện. Hãy thử tải lại.");
      }
    } finally {
      if (generation === loadGenerationRef.current) setLoading(false);
    }
  }, [token, session, profile, refetch]);

  useEffect(() => {
    if (session?.ledger_variant !== "expanded" || !token || !profile) return;
    void refreshEligibleExpenses();
  }, [session?.ledger_variant, token, profile?.snapshot_id, profile?.version, refreshEligibleExpenses]);

  useEffect(() => {
    const nextSessionId = session?.session_id ?? null;
    setPending(readPendingDraft(nextSessionId));
    setReceiptState(null);
    setSelectedSourceId("");
    const initialIds = initialParticipants(session?.profile_id);
    setParticipants(initialIds.map((id) => ({ id })));
    setPayerId(personForProfile(session?.profile_id).participantId);
    setItems([{ id: "item_1", amount: "", owners: initialIds }]);
    imageGenerationRef.current += 1;
    setImageFile(null);
    setReadingImage(false);
    setImageNotice("");
    nextItemSequenceRef.current = 1;
    setError("");
  }, [session?.session_id, session?.profile_id]);

  useEffect(() => {
    if (!pending || !session || !profile || pending.sessionId !== session.session_id) return;
    if (
      !pending.attempted &&
      (pending.draft.base_snapshot_id !== profile.snapshot_id || pending.draft.base_version !== profile.version)
    ) {
      removePendingDraft(pending.sessionId);
      setPending(null);
      setError("Bản nháp thuộc phiên hoặc phiên bản hồ sơ cũ nên đã bị xóa. Hãy tạo lại.");
      refetch();
    }
  }, [pending, session, profile, refetch]);

  if (!session || session.ledger_variant !== "expanded" || !token || !profile) return null;
  const activeSession = session;
  const activeProfile = profile;
  const activeToken = token;

  function updateParticipantCount(nextCount: number) {
    const nextIds = participants.map(({ id }) => id);
    for (const person of DEMO_PEOPLE) {
      if (nextIds.length >= nextCount) break;
      if (!nextIds.includes(person.participantId)) nextIds.push(person.participantId);
    }
    const next = nextIds.slice(0, nextCount).map((id) => ({ id }));
    const allowedIds = next.map((participant) => participant.id);
    setParticipants(next);
    if (!allowedIds.includes(payerId)) setPayerId(allowedIds[0] ?? personForProfile(session?.profile_id).participantId);
    setItems((current) =>
      current.map((item) => {
        const owners = item.owners.filter((owner) => allowedIds.includes(owner));
        return { ...item, owners: owners.length ? owners : [allowedIds[0] ?? personForProfile(session?.profile_id).participantId] };
      }),
    );
  }

  function updateItem(itemId: string, updater: (item: BillFormItem) => BillFormItem) {
    setItems((current) => current.map((item) => (item.id === itemId ? updater(item) : item)));
  }

  function addItem() {
    nextItemSequenceRef.current += 1;
    const nextId = `item_${nextItemSequenceRef.current}`;
    setItems((current) => [
      ...current,
      { id: nextId, amount: "", owners: participants.map(({ id }) => id) },
    ]);
  }

  async function readImage() {
    if (!imageFile || readingImage) return;
    if (imageFile.size > 5 * 1024 * 1024 || imageFile.size === 0) {
      setError("Chọn ảnh có dung lượng không quá 5 MB.");
      return;
    }
    const generation = ++imageGenerationRef.current;
    const sessionId = activeSession.session_id;
    const snapshotId = activeProfile.snapshot_id;
    const version = activeProfile.version;
    setReadingImage(true);
    setError("");
    setImageNotice("");
    try {
      const result = await api.readBillImage(activeToken, await imageFile.arrayBuffer());
      if (generation !== imageGenerationRef.current || contextRef.current.sessionId !== sessionId ||
          contextRef.current.snapshotId !== snapshotId || contextRef.current.version !== version) return;
      if (!Array.isArray(result.items) || !result.items.length || result.items.length > 50) throw new Error("invalid result");
      nextItemSequenceRef.current = result.items.length;
      setItems(result.items.map((item, index) => ({
        id: `item_${index + 1}`,
        name: typeof item.name === "string" ? item.name : "",
        amount: isInteger(item.amount_vnd, 1) ? String(item.amount_vnd) : "",
        owners: participants.map(({ id }) => id),
      })));
      setImageNotice(`Đã đọc ${result.items.length} dòng. ${isInteger(result.total_vnd, 1) ? `Tổng trên ảnh: ${vnd(result.total_vnd)}. ` : "Chưa đọc rõ tổng trên ảnh. "}Hãy kiểm tra tên, giá và người dùng từng món; phí hoặc giảm giá cần được đối chiếu thủ công.`);
    } catch (cause) {
      if (generation === imageGenerationRef.current && contextRef.current.sessionId === sessionId)
        setError(billImageError(cause));
    } finally {
      if (generation === imageGenerationRef.current && contextRef.current.sessionId === sessionId) setReadingImage(false);
    }
  }

  async function createPreview() {
    if (!selectedSourceId || creating || pending) return;
    const amounts = items.map((item) => parsePositiveInteger(item.amount));
    if (amounts.some((amount) => amount === null)) {
      setError("Nhập số tiền nguyên VND lớn hơn 0 cho từng món.");
      return;
    }
    const usedOwners = new Set(items.flatMap((item) => item.owners));
    if (participants.some((participant) => !usedOwners.has(participant.id))) {
      setError("Mỗi người tham gia cần thuộc ít nhất một món.");
      return;
    }
    if (items.some((item) => item.owners.length === 0)) {
      setError("Chọn ít nhất một người cho từng món.");
      return;
    }
    const body: BillSplitDraftRequest = {
      source_transaction_id: selectedSourceId,
      payer_participant_id: payerId,
      participants: participants.map(({ id }) => ({ participant_id: id })),
      items: items.map((item, index) => ({
        item_id: item.id,
        amount_vnd: amounts[index] as number,
        owner_participant_ids: item.owners,
      })),
      base_snapshot_id: activeProfile.snapshot_id,
      base_version: activeProfile.version,
    };
    const startedContext = {
      sessionId: activeSession.session_id,
      snapshotId: activeProfile.snapshot_id,
      version: activeProfile.version,
    };
    setCreating(true);
    setError("");
    try {
      const response = await api.createBillSplitDraft(activeToken, body);
      const current = contextRef.current;
      if (
        current.sessionId !== startedContext.sessionId ||
        current.snapshotId !== startedContext.snapshotId ||
        current.version !== startedContext.version ||
        response.base_snapshot_id !== startedContext.snapshotId ||
        response.base_version !== startedContext.version ||
        !isBillSplitDraftResponse(response)
      ) {
        refetch();
        setError("Hồ sơ đã thay đổi trước khi bản xem trước hiển thị. Hãy tải lại và lập lại bản chia.");
        return;
      }
      const nextPending: PendingBillDraft = {
        sessionId: activeSession.session_id,
        idempotencyKey: crypto.randomUUID(),
        attempted: false,
        draft: response,
      };
      savePendingDraft(nextPending);
      setPending(nextPending);
    } catch (cause) {
      const current = contextRef.current;
      if (
        current.sessionId !== startedContext.sessionId ||
        current.snapshotId !== startedContext.snapshotId ||
        current.version !== startedContext.version
      ) return;
      if (cause instanceof ApiError && cause.code === "conflict") {
        setError("Giao dịch hoặc hồ sơ đã thay đổi. Hãy tải lại danh sách rồi lập lại bản chia.");
        refetch();
        void refreshEligibleExpenses();
      } else if (cause instanceof ApiError && cause.code === "invalid") {
        setError("Tổng món phải khớp chính xác với khoản chi; hãy kiểm tra lại số tiền và người tham gia.");
      } else if (cause instanceof ApiError && cause.code === "not_found") {
        setError("Khoản chi không còn đủ điều kiện. Hãy chọn một khoản khác từ danh sách mới.");
        void refreshEligibleExpenses();
      } else {
        setError("Không tạo được bản xem trước. Kiểm tra kết nối rồi thử lại.");
      }
    } finally {
      if (contextRef.current.sessionId === startedContext.sessionId) setCreating(false);
    }
  }

  async function confirmPreview() {
    if (!pending || confirming) return;
    const current = contextRef.current;
    if (pending.sessionId !== current.sessionId) return;
    if (
      !pending.attempted &&
      (pending.draft.base_snapshot_id !== current.snapshotId || pending.draft.base_version !== current.version)
    ) {
      removePendingDraft(pending.sessionId);
      setPending(null);
      setError("Hồ sơ đã thay đổi. Bản chia cũ đã bị bỏ; hãy tải lại và lập lại.");
      refetch();
      return;
    }
    const startedSessionId = activeSession.session_id;
    const attemptedDraft = { ...pending, attempted: true };
    savePendingDraft(attemptedDraft);
    setPending(attemptedDraft);
    setConfirming(true);
    setError("");
    try {
      const response = await api.confirmBillSplit(activeToken, attemptedDraft.draft.bill_draft_id, attemptedDraft.idempotencyKey);
      if (contextRef.current.sessionId !== startedSessionId) {
        removePendingDraft(startedSessionId);
        return;
      }
      if (!isBillSplitReceipt(response) || response.bill_draft_id !== pending.draft.bill_draft_id) {
        setError("Chưa nhận được xác nhận hợp lệ. Bạn có thể thử lại an toàn.");
        return;
      }
      removePendingDraft(startedSessionId);
      setPending(null);
      setReceiptState({
        receipt: response,
        sessionId: startedSessionId,
        snapshotId: activeProfile.snapshot_id,
        payerId: pending.draft.preview.payer_participant_id,
      });
      setSelectedSourceId("");
      await refreshEligibleExpenses();
    } catch (cause) {
      if (contextRef.current.sessionId !== startedSessionId) return;
      if (cause instanceof ApiError && (cause.code === "conflict" || cause.code === "not_found")) {
        removePendingDraft(startedSessionId);
        setPending(null);
        setError(
          cause.code === "conflict"
            ? "Bản chia đã cũ hoặc khoản chi vừa được xử lý. Hãy tải lại danh sách trước khi lập lại."
            : "Không tìm thấy bản nháp. Hãy chọn khoản chi và lập lại bản chia.",
        );
        refetch();
        void refreshEligibleExpenses();
      } else {
        // Keep both draft and key: if the server committed before a network failure,
        // retrying this exact key returns the original receipt without duplicating.
        setError("Chưa nhận được xác nhận. Bạn có thể thử lại mà không tạo khoản chia trùng.");
      }
    } finally {
      if (contextRef.current.sessionId === startedSessionId) setConfirming(false);
    }
  }

  function cancelPreview() {
    if (pending) removePendingDraft(pending.sessionId);
    setPending(null);
    setError("");
  }

  const source = expenses.find((expense) => expense.transaction_id === selectedSourceId);
  const pendingIsCurrent =
    pending?.sessionId === activeSession.session_id &&
    (pending.attempted ||
      (pending.draft.base_snapshot_id === activeProfile.snapshot_id && pending.draft.base_version === activeProfile.version));

  return (
    <section className="panel workspace-card bill-split-flow" aria-label="Chia hóa đơn">
      <div className="panel-head">
        <h3>Chia một khoản chi</h3>
      </div>
      <p>Đọc ảnh hoặc nhập món, chọn người tham gia rồi xem lại trước khi xác nhận.</p>
      <p className="bill-help">{DEMO_RELATIONSHIP_GROUP.label}: An, Bình, Chi và Dũng.</p>

      {!pendingIsCurrent ? (
        <>
          <label className="bill-field" htmlFor="bill-source">
            Khoản chi
            <select
              id="bill-source"
              value={selectedSourceId}
              disabled={loading || creating || readingImage || expenses.length === 0}
              onChange={(event) => {
                setSelectedSourceId(event.target.value);
                imageGenerationRef.current += 1;
                setReadingImage(false);
                setReceiptState(null);
                setError("");
              }}
            >
              <option value="">{loading ? "Đang tải khoản chi…" : "Chọn khoản chi có sẵn"}</option>
              {expenses.map((expense) => (
                <option key={expense.transaction_id} value={expense.transaction_id}>
                  {formatExpense(expense)}
                </option>
              ))}
            </select>
          </label>
          {expenses.length === 0 && !loading && !error && <p>Hiện không có khoản chi nào đủ điều kiện để chia.</p>}

              <div className="bill-field">
                <label htmlFor="bill-image">Ảnh hóa đơn</label>
                <div className="bill-upload">
                  <input className="bill-upload-input" id="bill-image" type="file" accept="image/jpeg,image/png,image/gif,image/webp,image/heic,image/heif,image/avif,image/bmp,image/tiff,.heic,.heif,.avif,.bmp,.tif,.tiff" disabled={readingImage || creating} onChange={(event) => setImageFile(event.target.files?.[0] ?? null)} />
                  <label className={"bill-upload-button" + (readingImage || creating ? " bill-upload-button--disabled" : "")} htmlFor="bill-image">Chọn ảnh</label>
                  <span className="bill-upload-name">{imageFile?.name ?? "Chưa chọn ảnh"}</span>
                </div>
                <p className="bill-help">JPG, PNG, HEIC/HEIF, AVIF, WebP, GIF, BMP hoặc TIFF · tối đa 5 MB. Ảnh được gửi tới DeepSeek để đọc; hãy kiểm tra kết quả.</p>
                {!source && <p className="bill-help">Bạn có thể đọc ảnh trước; chọn khoản chi trước khi xác nhận.</p>}
                <button type="button" className="button-secondary bill-read-button" disabled={!imageFile || readingImage || creating} onClick={() => void readImage()}>{readingImage ? "Đang đọc ảnh…" : "Đọc ảnh hóa đơn"}</button>
                {imageNotice && <p role="status">{imageNotice}</p>}
              </div>
          {(source || imageNotice) && (
            <>
              <div className="bill-field">
                <span>Ai đã thanh toán khoản này?</span>
                <select aria-label="Người thanh toán" value={payerId} onChange={(event) => setPayerId(event.target.value)}>
                  {participants.map((participant, index) => (
                    <option key={participant.id} value={participant.id}>{personName(participant.id, index)}</option>
                  ))}
                </select>
              </div>

              <div className="bill-participant-controls">
                <span>Người tham gia: {participants.length}/{MAX_PARTICIPANTS}</span>
                <button
                  type="button"
                  className="button-secondary"
                  disabled={participants.length >= MAX_PARTICIPANTS || creating || readingImage}
                  onClick={() => updateParticipantCount(participants.length + 1)}
                >
                  Thêm người
                </button>
                {participants.length > 2 && (
                  <button
                    type="button"
                    className="button-secondary"
                    disabled={creating || readingImage}
                    onClick={() => updateParticipantCount(participants.length - 1)}
                  >
                    Bớt người cuối
                  </button>
                )}
              </div>

              <div className="bill-item-list" aria-label="Các món trong hóa đơn">
                {items.map((item, itemIndex) => (
                  <fieldset key={item.id} className="bill-item" disabled={readingImage}>
                    <legend>Món {itemIndex + 1}</legend>
                    <label className="bill-field">
                      Tên món
                      <input aria-label={`Tên món ${itemIndex + 1}`} value={item.name ?? ""} onChange={(event) => updateItem(item.id, (current) => ({ ...current, name: event.target.value }))} />
                    </label>
                    <label className="bill-field">
                      Số tiền (VND nguyên)
                      <input
                        aria-label={`Số tiền món ${itemIndex + 1}`}
                        inputMode="numeric"
                        pattern="[0-9]*"
                        value={item.amount}
                        onChange={(event) => updateItem(item.id, (current) => ({ ...current, amount: event.target.value }))}
                      />
                    </label>
                    <div className="bill-owner-list" role="group" aria-label={`Ai dùng món ${itemIndex + 1}`}>
                      {participants.map((participant, index) => (
                        <label key={participant.id}>
                          <input
                            type="checkbox"
                            checked={item.owners.includes(participant.id)}
                            onChange={(event) =>
                              updateItem(item.id, (current) => ({
                                ...current,
                                owners: event.target.checked
                                  ? [...current.owners, participant.id]
                                  : current.owners.filter((owner) => owner !== participant.id),
                              }))
                            }
                          />
                          {personName(participant.id, index)}
                        </label>
                      ))}
                    </div>
                    {items.length > 1 && (
                      <button
                        type="button"
                        className="button-secondary"
                        disabled={creating}
                        onClick={() => setItems((current) => current.filter((candidate) => candidate.id !== item.id))}
                      >
                        Xóa món {itemIndex + 1}
                      </button>
                    )}
                  </fieldset>
                ))}
              </div>
              <div className="bill-actions">
                <button
                  type="button"
                  className="button-secondary"
                  disabled={creating || readingImage || items.length >= 50}
                  onClick={addItem}
                >
                  Thêm món
                </button>
                <button type="button" disabled={creating || readingImage || !source} onClick={() => void createPreview()}>
                  {creating ? "Đang lập bản xem trước…" : "Xem trước phân bổ"}
                </button>
              </div>
              <p className="bill-help">Tổng các món phải bằng khoản chi đã chọn. Tên món chỉ dùng để kiểm tra trên màn hình; bản chia lưu số tiền và người tham gia.</p>
            </>
          )}
        </>
      ) : (
        <BillSplitPreviewCard
          preview={pending.draft.preview}
          confirming={confirming}
          retry={pending.attempted || Boolean(error)}
          error={error}
          onCancel={cancelPreview}
          onConfirm={() => void confirmPreview()}
        />
      )}

      {error && !pendingIsCurrent && <p role="alert" className="error">{error}</p>}
      {currentReceipt && (
        <div className="bill-receipt" role="status" aria-live="polite" aria-labelledby="bill-receipt-title">
          <h4 id="bill-receipt-title">Đã xác nhận chia hóa đơn</h4>
          <p>Phần {personName(receiptState?.payerId ?? payerId)} chịu: {vnd(currentReceipt.payer_share_vnd)} · Cần thu lại: {vnd(currentReceipt.receivable_vnd)}</p>
          <p>Khoản chi gốc không bị ghi lần hai.</p>
        </div>
      )}
    </section>
  );
}

interface BillSplitPreviewCardProps {
  preview: BillSplitPreview;
  confirming: boolean;
  retry: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: () => void;
}

function BillSplitPreviewCard({ preview, confirming, retry, error, onCancel, onConfirm }: BillSplitPreviewCardProps) {
  return (
    <div className="bill-preview" aria-labelledby="bill-preview-title">
      <div className="panel-head">
        <h4 id="bill-preview-title">Xem trước phân bổ</h4>
        <span>{preview.source_transaction_date} · {preview.source_category}</span>
      </div>
      <div className="metrics">
        <div><span>Tổng khoản chi</span><strong>{vnd(preview.total_vnd)}</strong></div>
        <div><span>{personName(preview.payer_participant_id)} chịu</span><strong>{vnd(preview.payer_share_vnd)}</strong></div>
        <div><span>Cần thu lại</span><strong>{vnd(preview.receivable_vnd)}</strong></div>
      </div>
      <h5>Phần mỗi người</h5>
      <ul className="bill-share-list">
        {preview.participants.map((participant, index) => (
          <li key={participant.participant_id}><span>{personName(participant.participant_id, index)}</span><strong>{vnd(participant.share_vnd)}</strong></li>
        ))}
      </ul>
      <h5>Phân bổ từng món</h5>
      <ul className="bill-share-list">
        {preview.items.map((item, index) => (
          <li key={item.item_id}>
            <span>Món {index + 1} · {vnd(item.amount_vnd)}</span>
            <span>{item.shares.map((share) => {
              const participantIndex = preview.participants.findIndex((participant) => participant.participant_id === share.participant_id);
              return `${personName(share.participant_id, participantIndex)}: ${vnd(share.share_vnd)}`;
            }).join(" · ")}</span>
          </li>
        ))}
      </ul>
      <p className="bill-help">Xác nhận sẽ lưu phân bổ và khoản phải thu. Giao dịch gốc và tổng tiền ra không bị ghi lần hai.</p>
      {error && <p role="alert" className="error">{error}</p>}
      <div className="bill-actions">
        <button type="button" className="button-secondary" disabled={confirming} onClick={onCancel}>Hủy bản xem trước</button>
        <button type="button" disabled={confirming} aria-busy={confirming} onClick={onConfirm}>
          {confirming ? "Đang xác nhận…" : retry ? "Thử xác nhận lại" : "Xác nhận chia hóa đơn"}
        </button>
      </div>
    </div>
  );
}
