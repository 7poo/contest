import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import type { AgentTurnResponse, Profile, Session, UiEventEnvelope } from "../api";
import type { MicDemoController } from "../voice/useMicDemo";
import type { MicPermissionState } from "../voice/types";
import { selectVoiceAdapter } from "../voice/selectAdapter";
import { UnavailableRealtimeAdapter } from "../voice/realtimeProviderAdapter";
import type { FallbackReason } from "../voice/providerAdapter";
import { addDays, addMonths } from "./dates";
import {
  acceptAgentTurnResponse,
  beginEventTurn,
  createEventReducerState,
  type EventReducerState,
} from "./eventReducer";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
}

export interface Suggestion {
  id: string;
  label: string;
  icon: string;
  horizon: "30_days" | "3_months" | "next_year_end";
}

interface WorkflowCursor {
  session_id: string;
  snapshot_id: string;
  workflow_id: string;
  workflow_revision: number;
}

const WORKFLOW_STORAGE_KEY = "fintwin.agent.workflow";

function readWorkflowCursor(sessionId: string | null, snapshotId: string | null): WorkflowCursor | null {
  if (!sessionId || !snapshotId) return null;
  try {
    const raw = sessionStorage.getItem(WORKFLOW_STORAGE_KEY);
    if (!raw) return null;
    const value: unknown = JSON.parse(raw);
    if (!value || typeof value !== "object" || Array.isArray(value)) {
      sessionStorage.removeItem(WORKFLOW_STORAGE_KEY);
      return null;
    }
    const candidate = value as Partial<WorkflowCursor>;
    const valid =
      candidate.session_id === sessionId &&
      candidate.snapshot_id === snapshotId &&
      typeof candidate.workflow_id === "string" &&
      candidate.workflow_id.length > 0 &&
      typeof candidate.workflow_revision === "number" &&
      Number.isSafeInteger(candidate.workflow_revision) &&
      candidate.workflow_revision >= 0;
    if (!valid) {
      sessionStorage.removeItem(WORKFLOW_STORAGE_KEY);
      return null;
    }
    return candidate as WorkflowCursor;
  } catch {
    sessionStorage.removeItem(WORKFLOW_STORAGE_KEY);
    return null;
  }
}

function writeWorkflowCursor(cursor: WorkflowCursor | null): void {
  try {
    if (cursor) sessionStorage.setItem(WORKFLOW_STORAGE_KEY, JSON.stringify(cursor));
    else sessionStorage.removeItem(WORKFLOW_STORAGE_KEY);
  } catch {
    // A current in-memory workflow can continue even if tab storage is blocked.
  }
}

/** The same text gateway serves suggestion chips and free-text questions. */
export const SUGGESTIONS: Suggestion[] = [
  { id: "month", label: "Mức chi an toàn 30 ngày tới", icon: "📅", horizon: "30_days" },
  { id: "quarter", label: "An toàn trong 3 tháng tới", icon: "📊", horizon: "3_months" },
  { id: "year", label: "Mức chi an toàn đến hết năm sau", icon: "🧭", horizon: "next_year_end" },
];

export interface ChatState {
  messages: ChatMessage[];
  events: UiEventEnvelope[];
  busy: boolean;
  error: string;
  askSuggestion: (suggestion: Suggestion, asOf: string) => Promise<void>;
  askFreeText: (text: string) => Promise<void>;
  /**
   * Mic-button path (F07 wiring). `micPermission` is the real outcome of the
   * browser's own getUserMedia prompt (from `useMicDemo`'s `tapMic()`), not a
   * guess — `selectVoiceAdapter()` uses it to decide why it is falling back.
   * There is no speech-to-text in this repo, so `text` is whatever the user
   * already typed in the input box; if it is empty, this only reports why
   * voice is unavailable and sends nothing (no fabricated turn).
   */
  askViaMic: (text: string, micPermission: MicPermissionState) => Promise<void>;
  /** Honest "voice fell back to text" indicator for the mic button's status line; null once there is nothing to report. */
  voiceFallbackNotice: string | null;
  /** Clears structured results after a receipt or snapshot change. */
  clearWorkspace: () => void;
}

/**
 * Vietnamese copy for each `FallbackReason` the adapter boundary can report.
 * Every branch tells the user how to continue with text without implying a
 * request was sent or succeeded — speech is never presented as understood.
 */
const FALLBACK_NOTICE: Record<FallbackReason, string> = {
  mic_permission_denied: "Trình duyệt từ chối quyền dùng mic — hãy nhập câu hỏi để tiếp tục bằng văn bản.",
  mic_unavailable: "Thiết bị này không hỗ trợ mic — hãy nhập câu hỏi để tiếp tục bằng văn bản.",
  no_provider_configured: "Giọng nói chưa được cấu hình trong bản demo này — hãy nhập câu hỏi để tiếp tục bằng văn bản.",
  webrtc_connect_failed: "Không kết nối được dịch vụ giọng nói — hãy nhập câu hỏi để tiếp tục bằng văn bản.",
  provider_disconnected: "Mất kết nối giọng nói — hãy nhập câu hỏi để tiếp tục bằng văn bản.",
  explicit_user_choice: "Đã chọn dùng văn bản — hãy nhập câu hỏi để gửi.",
};

function errorMessage(cause: unknown): string {
  if (!(cause instanceof ApiError)) return "Không gửi được câu hỏi. Kiểm tra kết nối rồi thử lại.";
  switch (cause.code) {
    case "unauthorized":
      return "Phiên đã hết hạn. Hãy tạo phiên demo mới.";
    case "invalid":
      return "Yêu cầu chưa hợp lệ hoặc còn thiếu thông tin. Hãy diễn đạt rõ hơn rồi thử lại.";
    case "conflict":
      return "Hồ sơ đã thay đổi. Hãy tải lại dữ liệu rồi hỏi lại.";
    case "rate_limited":
      return "Đã vượt giới hạn yêu cầu. Vui lòng thử lại sau.";
    case "server_error":
      return "Trợ lý đang gặp sự cố. Vui lòng thử lại sau.";
    case "timeout":
      return "Yêu cầu mất quá nhiều thời gian. Kiểm tra kết nối rồi thử lại.";
    case "network_error":
      return "Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại.";
    case "not_found":
      return "Không tìm thấy dữ liệu cho yêu cầu này.";
    default:
      return "Yêu cầu không thành công. Hãy thử lại.";
  }
}

/**
 * In-memory text transcript and structured UI events. Every user turn goes
 * through the authenticated `/agent/turns` gateway; this hook never chooses a
 * horizon or computes a financial result in the browser.
 */
export function useAgentChat(profile: Profile | null, session: Session | null, voice: MicDemoController): ChatState {
  const sessionId = session?.session_id ?? null;
  const snapshotId = profile?.snapshot_id ?? null;
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [eventState, setEventState] = useState<EventReducerState>(() =>
    createEventReducerState(sessionId, snapshotId),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [voiceFallbackNotice, setVoiceFallbackNotice] = useState<string | null>(null);
  const eventStateRef = useRef(eventState);
  const contextRef = useRef({ sessionId, snapshotId });
  const controllerRef = useRef<AbortController | null>(null);
  const workflowRef = useRef<WorkflowCursor | null>(null);

  // The refs update during render so a response that races a session/profile
  // change is rejected before the effect below has a chance to run.
  contextRef.current = { sessionId, snapshotId };

  useEffect(() => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    const next = createEventReducerState(sessionId, snapshotId);
    eventStateRef.current = next;
    setEventState(next);
    workflowRef.current = readWorkflowCursor(sessionId, snapshotId);
    if (!sessionId || !snapshotId) writeWorkflowCursor(null);
    setMessages([]);
    setBusy(false);
    setError("");
    setVoiceFallbackNotice(null);
    voice.setProcessing(false);
    return () => controllerRef.current?.abort();
  }, [sessionId, snapshotId, voice.setProcessing]);

  /**
   * Shared turn engine. `sendTurn` is the only thing that differs between
   * the plain text path and the mic-button path below — everything about
   * stale-turn/session/snapshot handling, busy state and error mapping is
   * identical for both, so there is exactly one place that owns it (not a
   * second copy for "voice").
   */
  const runTurn = useCallback(
    async (
      inputText: string,
      sendTurn: (
        turnContext: { sessionId: string; snapshotId: string; token: string },
        signal: AbortSignal,
      ) => Promise<AgentTurnResponse>,
    ) => {
      if (!inputText || !session || !profile) return;
      if (inputText.length > 2000) {
        setError("Câu hỏi tối đa 2.000 ký tự.");
        return;
      }
      const turnContext = { sessionId: session.session_id, snapshotId: profile.snapshot_id, token: session.token };

      // A new intent interrupts the prior request. The generation check in
      // eventReducer is the final guard if an abort arrives too late.
      controllerRef.current?.abort();
      const controller = new AbortController();
      controllerRef.current = controller;
      const started = beginEventTurn(eventStateRef.current, turnContext.sessionId, turnContext.snapshotId);
      eventStateRef.current = started.state;
      setEventState(started.state);
      setMessages((previous) => [
        ...previous,
        { id: crypto.randomUUID(), role: "user", text: inputText },
      ]);
      setBusy(true);
      setError("");
      voice.setProcessing(true);

      try {
        const response = await sendTurn(turnContext, controller.signal);
        const currentContext = contextRef.current;
        if (
          controller.signal.aborted ||
          currentContext.sessionId !== turnContext.sessionId ||
          currentContext.snapshotId !== turnContext.snapshotId
        ) {
          return;
        }
        const workflowId = response.workflow_id;
        const workflowRevision = response.workflow_revision;
        const hasNoWorkflow = workflowId == null && workflowRevision == null;
        const hasWorkflow =
          typeof workflowId === "string" &&
          workflowId.length > 0 &&
          typeof workflowRevision === "number" &&
          Number.isSafeInteger(workflowRevision) &&
          workflowRevision >= 0 &&
          response.workflow?.snapshot_id === turnContext.snapshotId;
        if (!hasNoWorkflow && !hasWorkflow) {
          setError("Không nhận được trạng thái tác vụ hợp lệ. Hãy tải lại phiên rồi thử lại.");
          return;
        }
        const accepted = acceptAgentTurnResponse(eventStateRef.current, started.requestId, response);
        if (!accepted.accepted) {
          setError("Không nhận được phản hồi hợp lệ từ trợ lý. Hãy thử lại.");
          return;
        }
        eventStateRef.current = accepted.state;
        setEventState(accepted.state);
        if (hasWorkflow && typeof workflowId === "string" && typeof workflowRevision === "number") {
          if (response.workflow?.status === "completed") {
            workflowRef.current = null;
            writeWorkflowCursor(null);
          } else {
            const cursor: WorkflowCursor = {
              session_id: turnContext.sessionId,
              snapshot_id: turnContext.snapshotId,
              workflow_id: workflowId,
              workflow_revision: workflowRevision,
            };
            workflowRef.current = cursor;
            writeWorkflowCursor(cursor);
          }
        }
        setMessages((previous) => [
          ...previous,
          { id: crypto.randomUUID(), role: "assistant", text: accepted.assistant_text ?? "" },
        ]);
      } catch (cause) {
        const currentContext = contextRef.current;
        if (
          !controller.signal.aborted &&
          eventStateRef.current.request_id === started.requestId &&
          currentContext.sessionId === turnContext.sessionId &&
          currentContext.snapshotId === turnContext.snapshotId
        ) {
          setError(errorMessage(cause));
        }
      } finally {
        if (eventStateRef.current.request_id === started.requestId) {
          controllerRef.current = null;
          setBusy(false);
          voice.setProcessing(false);
        }
      }
    },
    [session, profile, voice.setProcessing],
  );

  const submitText = useCallback(
    (rawText: string) => {
      const inputText = rawText.trim();
      return runTurn(inputText, (turnContext, signal) => {
        const cursor = workflowRef.current;
        const workflowFields =
          cursor?.session_id === turnContext.sessionId && cursor.snapshot_id === turnContext.snapshotId
            ? { workflow_id: cursor.workflow_id, workflow_revision: cursor.workflow_revision }
            : {};
        return api.postAgentTurn(
          turnContext.token,
          { input_text: inputText, snapshot_id: turnContext.snapshotId, ...workflowFields },
          signal,
        );
      });
    },
    [runTurn],
  );

  /**
   * Mic-button path (F07). `selectVoiceAdapter()` is always called with the
   * real mic-permission outcome and the always-unavailable realtime adapter
   * factory — today that always resolves to `TextFallbackAdapter`, which
   * sends through this same `runTurn` engine via `adapter.sendUserTurn()`
   * (not a second fetch call), so it inherits the identical stale-turn,
   * session and snapshot protections `submitText` already has. The
   * fallback reason is surfaced via `voiceFallbackNotice` before anything is
   * sent, so the "voice fell back to text" indicator is honest even when
   * there is no typed text to send (nothing is sent in that case).
   */
  const askViaMic = useCallback(
    async (rawText: string, micPermission: MicPermissionState) => {
      if (!session || !profile) return;
      const inputText = rawText.trim();
      const adapterContext = {
        sessionId: session.session_id,
        snapshotId: profile.snapshot_id,
        token: session.token,
      };
      const { adapter, fallbackReason } = await selectVoiceAdapter(
        { providerConfigured: false, micPermission },
        adapterContext,
        () => new UnavailableRealtimeAdapter(),
      );
      setVoiceFallbackNotice(fallbackReason ? FALLBACK_NOTICE[fallbackReason] : null);
      if (!inputText) return;
      await runTurn(inputText, (_turnContext, signal) => adapter.sendUserTurn({ text: inputText }, signal));
    },
    [session, profile, runTurn],
  );

  const askSuggestion = useCallback(
    (suggestion: Suggestion, asOf: string) => {
      let horizonDate: string;
      if (suggestion.horizon === "30_days") horizonDate = addDays(asOf, 30);
      else if (suggestion.horizon === "3_months") horizonDate = addMonths(asOf, 3);
      else horizonDate = `${Number(asOf.slice(0, 4)) + 1}-12-31`;
      return submitText(`Mức chi an toàn đến ngày ${horizonDate}.`);
    },
    [submitText],
  );
  const askFreeText = useCallback((text: string) => submitText(text), [submitText]);

  const clearWorkspace = useCallback(() => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    const next = {
      ...createEventReducerState(sessionId, snapshotId),
      request_id: eventStateRef.current.request_id + 1,
    };
    eventStateRef.current = next;
    setEventState(next);
    workflowRef.current = null;
    writeWorkflowCursor(null);
    setBusy(false);
    voice.setProcessing(false);
  }, [sessionId, snapshotId, voice.setProcessing]);

  const contextMatches = eventState.session_id === sessionId && eventState.snapshot_id === snapshotId;
  return {
    messages: contextMatches ? messages : [],
    events: contextMatches ? eventState.events : [],
    busy: contextMatches && busy,
    error,
    askSuggestion,
    askFreeText,
    askViaMic,
    voiceFallbackNotice,
    clearWorkspace,
  };
}
