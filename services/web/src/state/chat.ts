import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { ChatImageError } from "../api/conversations";
import type { AgentTurnResponse, Profile, Session, UiEventEnvelope } from "../api";
import type { MicDemoController } from "../voice/useMicDemo";
import { selectVoiceAdapter } from "../voice/selectAdapter";
import { RealtimeProviderAdapter } from "../voice/realtimeProviderAdapter";
import { LocalSttProviderAdapter } from "../voice/localSttProviderAdapter";
import { StreamingSpeechPlayer } from "../voice/streamingSpeechPlayer";
import { openMicCapture, VoiceEndpoint } from "../voice/micCapture";
import { transcribeVoice } from "../voice/voiceInput";
import { ProviderUnavailableError, type FallbackReason, type VoiceProviderAdapter } from "../voice/providerAdapter";
import { addDays, addMonths } from "./dates";
import {
  acceptAgentTurnResponse,
  beginEventTurn,
  createEventReducerState,
  type WorkflowComparisonCursor,
  type EventReducerState,
} from "./eventReducer";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
}

interface WorkflowCursor {
  session_id: string;
  snapshot_id: string;
  base_version: number;
  workflow_id: string;
  workflow_revision: number;
}

const WORKFLOW_STORAGE_KEY = "fintwin.agent.workflow";
const TURN_STILL_PROCESSING_DETAIL = "agent turn is still processing; retry with the same request_id";
const CONVERSATION_STORAGE_KEY = "fintwin.active.conversation";

function realtimeVoiceEnabled(): boolean {
  const configured = (import.meta.env.VITE_FINTWIN_REALTIME_ENABLED as string | undefined) ?? "";
  return ["1", "true", "yes", "on"].includes(configured.trim().toLowerCase());
}

function localVoiceEnabled(): boolean {
  return import.meta.env.VITE_FINTWIN_LOCAL_VOICE_ENABLED === "1";
}

function duplexVoiceEnabled(): boolean {
  return localVoiceEnabled() && import.meta.env.VITE_FINTWIN_DUPLEX_VOICE_ENABLED === "1";
}

async function probeMicrophonePermission(signal: AbortSignal): Promise<"granted" | "denied" | "unavailable"> {
  if (!navigator.mediaDevices?.getUserMedia) return "unavailable";
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
    stream.getTracks().forEach((track) => track.stop());
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    return "granted";
  } catch (cause) {
    if (signal.aborted) throw cause;
    const errorName = cause && typeof cause === "object" && "name" in cause ? String(cause.name) : "";
    return ["NotAllowedError", "PermissionDeniedError", "SecurityError"].includes(errorName)
      ? "denied"
      : "unavailable";
  }
}

function speakAcceptedText(text: string, setSpeaking: MicDemoController["setSpeaking"]): boolean {
  if (typeof window === "undefined" || !("speechSynthesis" in window) || typeof SpeechSynthesisUtterance === "undefined") {
    return false;
  }
  const synthesis = window.speechSynthesis;
  const vietnameseVoice = synthesis
    .getVoices()
    .find((candidate) => candidate.localService && candidate.lang.toLowerCase().startsWith("vi"));
  if (!vietnameseVoice) return false;

  try {
    synthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.voice = vietnameseVoice;
    utterance.lang = vietnameseVoice.lang;
    utterance.onstart = () => setSpeaking(true);
    utterance.onend = () => setSpeaking(false);
    utterance.onerror = () => setSpeaking(false);
    synthesis.speak(utterance);
    return true;
  } catch {
    setSpeaking(false);
    return false;
  }
}

function readWorkflowCursor(sessionId: string | null, snapshotId: string | null, version: number | null): WorkflowCursor | null {
  if (!sessionId || !snapshotId || version === null) return null;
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
      candidate.base_version === version &&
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

export interface ChatState {
  messages: ChatMessage[];
  conversationId: string | null;
  conversations: { id: string; title: string }[];
  newConversation: () => void;
  openConversation: (id: string) => Promise<void>;
  deleteConversation: (id: string) => Promise<boolean>;
  events: UiEventEnvelope[];
  busy: boolean;
  error: string;
  askFreeText: (text: string) => Promise<void>;
  addLocalExchange: (userText: string, assistantText: string) => void;
  askWithImage: (text: string, image: File) => Promise<boolean>;
  /** Start a click-to-talk capture. Returns true if typed text was sent by fallback. */
  startVoiceTurn: (text: string) => Promise<boolean>;
  /** Commit the active audio turn and submit its final transcript through /agent/turns. */
  stopVoiceTurn: () => Promise<void>;
  stopSpeech: () => void;
  callAvailable: boolean;
  callActive: boolean;
  callConnecting: boolean;
  callMuted: boolean;
  callAutomatic: boolean;
  toggleCallMic: () => void;
  endCall: () => void;
  toggleCall: () => void;
  sendCallUtterance: () => void;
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
  no_speech_detected: "Chưa nghe rõ lời nói. Hãy nói lại gần mic hoặc nhập câu hỏi.",
  explicit_user_choice: "Đã chọn dùng văn bản — hãy nhập câu hỏi để gửi.",
};

const CALL_NO_MIC_SIGNAL = "Chưa thấy tín hiệu từ mic. Hãy nói thử và kiểm tra mic đang chọn trong trình duyệt.";

function errorMessage(cause: unknown): string {
  if (cause instanceof ChatImageError) return cause.message;
  if (!(cause instanceof ApiError)) return "Không gửi được câu hỏi. Kiểm tra kết nối rồi thử lại.";
  switch (cause.code) {
    case "unauthorized":
      return "Phiên đã hết hạn. Hãy tạo phiên demo mới.";
    case "invalid":
      return "Yêu cầu chưa hợp lệ hoặc còn thiếu thông tin. Hãy diễn đạt rõ hơn rồi thử lại.";
    case "api_version_mismatch":
      return "Máy chủ API đang chạy phiên bản cũ. Hãy khởi động lại API từ mã nguồn hiện tại, rồi tải lại trang.";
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
  const profileVersion = profile?.version ?? null;
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [conversations, setConversations] = useState<{ id: string; title: string }[]>([]);
  const conversationRef = useRef<string | null>(null);
  const [eventState, setEventState] = useState<EventReducerState>(() =>
    createEventReducerState(sessionId, snapshotId),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [voiceFallbackNotice, setVoiceFallbackNotice] = useState<string | null>(null);
  const [callActive, setCallActive] = useState(false);
  const [callConnecting, setCallConnecting] = useState(false);
  const [callMuted, setCallMuted] = useState(false);
  const [callAutomatic, setCallAutomatic] = useState(false);
  const [activeProfileVersion, setActiveProfileVersion] = useState<number | null>(profileVersion);
  const eventStateRef = useRef(eventState);
  const contextRef = useRef({ sessionId, snapshotId, version: profileVersion });
  const controllerRef = useRef<AbortController | null>(null);
  const [speechPlayer] = useState(() => new StreamingSpeechPlayer());
  const callRef = useRef<{ close: () => void; send: () => void; toggleMic: () => void } | null>(null);
  const voiceStartControllerRef = useRef<AbortController | null>(null);
  const activeVoiceRef = useRef<{
    adapter: VoiceProviderAdapter;
    unsubscribe: () => void;
    sessionId: string;
    snapshotId: string;
    version: number;
  } | null>(null);
  const workflowRef = useRef<WorkflowCursor | null>(null);

  const stopSpeech = useCallback(() => {
    speechPlayer.stop();
    if (typeof window !== "undefined" && "speechSynthesis" in window) window.speechSynthesis.cancel();
    voice.setSpeaking(false);
    if (callRef.current) voice.setListening(true);
  }, [speechPlayer, voice.setSpeaking, voice.setListening]);

  const stopActiveVoice = useCallback(() => {
    callRef.current?.close();
    stopSpeech();
    voiceStartControllerRef.current?.abort();
    voiceStartControllerRef.current = null;
    const activeVoice = activeVoiceRef.current;
    activeVoiceRef.current = null;
    if (activeVoice) {
      activeVoice.unsubscribe();
      activeVoice.adapter.disconnect();
    }

    voice.setListening(false);
    voice.setProcessing(false);
  }, [stopSpeech, voice.setListening, voice.setProcessing]);

  useEffect(() => {
    window.addEventListener("pagehide", stopActiveVoice);
    return () => {
      window.removeEventListener("pagehide", stopActiveVoice);
      speechPlayer.dispose();
    };
  }, [speechPlayer, stopActiveVoice]);

  // The refs update during render so a response that races a session/profile
  // change is rejected before the effect below has a chance to run.
  contextRef.current = { sessionId, snapshotId, version: profileVersion };

  useEffect(() => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    stopActiveVoice();
    const next = createEventReducerState(sessionId, snapshotId);
    eventStateRef.current = next;
    setEventState(next);
    workflowRef.current = readWorkflowCursor(sessionId, snapshotId, profileVersion);
    setActiveProfileVersion(profileVersion);
    if (!sessionId || !snapshotId) writeWorkflowCursor(null);
    setMessages([]);
    conversationRef.current = null;
    setConversationId(null);
    setConversations([]);
    if (session) {
      const key = `${CONVERSATION_STORAGE_KEY}.${session.session_id}`;
      const savedId = sessionStorage.getItem(key);
      if (savedId) {
        conversationRef.current = savedId;
        setConversationId(savedId);
        void api.getConversation(session.token, savedId).then((saved) => {
          if (contextRef.current.sessionId === session.session_id && conversationRef.current === savedId) {
            setMessages(saved.messages ?? []);
          }
        }).catch(() => {
          if (conversationRef.current === savedId) {
            conversationRef.current = null;
            setConversationId(null);
            sessionStorage.removeItem(key);
          }
        });
      }
      void api.listConversations(session.token).then((saved) => {
        if (contextRef.current.sessionId === session.session_id) {
          setConversations(saved.conversations.map((item) => ({ id: item.id, title: item.title || "Cuộc trò chuyện" })));
        }
      }).catch(() => undefined);
    }
    setBusy(false);
    setError("");
    setVoiceFallbackNotice(null);
    voice.setProcessing(false);
    return () => {
      controllerRef.current?.abort();
      stopActiveVoice();
    };
  }, [sessionId, snapshotId, profileVersion, stopActiveVoice, voice.setProcessing]);

  /** Text and voice share response validation, stale context checks, and the event reducer. */
  const runTurn = useCallback(
    async (
      inputText: string,
      sendTurn: (
        turnContext: { sessionId: string; snapshotId: string; version: number; token: string },
        signal: AbortSignal,
        requestId: string,
      ) => Promise<AgentTurnResponse>,
      options: { allowEmpty?: boolean; speakAcceptedResponse?: boolean; onAccepted?: () => void; onError?: (message: string) => void } = {},
    ) => {
      if ((!inputText && !options.allowEmpty) || !session || !profile) return;
      if (inputText.length > 2000) {
        setError("Câu hỏi tối đa 2.000 ký tự.");
        return;
      }
      const turnContext = {
        sessionId: session.session_id,
        snapshotId: profile.snapshot_id,
        version: profile.version,
        token: session.token,
      };
      const clientRequestId = crypto.randomUUID();

      // A new intent interrupts the prior request. The generation check in
      // eventReducer is the final guard if an abort arrives too late.
      controllerRef.current?.abort();
      const controller = new AbortController();
      controllerRef.current = controller;
      const currentWorkflow = workflowRef.current;
      const workflowCursor: WorkflowComparisonCursor | undefined =
        currentWorkflow?.session_id === turnContext.sessionId &&
        currentWorkflow.snapshot_id === turnContext.snapshotId &&
        currentWorkflow.base_version === turnContext.version
          ? {
              workflow_id: currentWorkflow.workflow_id,
              workflow_revision: currentWorkflow.workflow_revision,
            }
          : undefined;
      const started = beginEventTurn(
        eventStateRef.current,
        turnContext.sessionId,
        turnContext.snapshotId,
        workflowCursor,
      );
      eventStateRef.current = started.state;
      setEventState(started.state);
      if (inputText) {
        setMessages((previous) => [...previous, { id: crypto.randomUUID(), role: "user", text: inputText }]);
      }
      setBusy(true);
      setError("");
      voice.setProcessing(true);

      try {
        const response = await sendTurn(turnContext, controller.signal, clientRequestId);
        const currentContext = contextRef.current;
        if (
          controller.signal.aborted ||
          currentContext.sessionId !== turnContext.sessionId ||
          currentContext.snapshotId !== turnContext.snapshotId ||
          currentContext.version !== turnContext.version
        ) {
          return;
        }
        const workflowId = response.workflow_id;
        const workflowRevision = response.workflow_revision;
        const hasNoWorkflow = workflowId == null && workflowRevision == null && response.workflow == null;
        const hasWorkflow =
          typeof workflowId === "string" &&
          workflowId.length > 0 &&
          typeof workflowRevision === "number" &&
          Number.isSafeInteger(workflowRevision) &&
          workflowRevision >= 0 &&
          response.workflow?.snapshot_id === turnContext.snapshotId &&
          response.workflow?.base_version === turnContext.version;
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
              base_version: turnContext.version,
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
        options.onAccepted?.();
        if (options.speakAcceptedResponse && accepted.assistant_text) {
          const text = accepted.assistant_text;
          if (localVoiceEnabled()) {
            let startedPlayback = false;
            await speechPlayer.play(turnContext.token, {
              turn_id: response.turn_id,
              snapshot_id: turnContext.snapshotId,
            }, () => {
              startedPlayback = true;
              voice.setSpeaking(true);
            }).then((outcome) => {
              if (outcome === "stopped" || controller.signal.aborted) return;
              if (outcome === "unavailable" && !startedPlayback && !callRef.current && speakAcceptedText(text, voice.setSpeaking)) {
                return;
              }
              if (outcome === "unavailable") setVoiceFallbackNotice("Chưa phát được âm thanh. Bạn có thể đọc câu trả lời trong chat.");
              voice.setSpeaking(false);
              if (callRef.current) voice.setListening(true);
            });
          } else {
            speakAcceptedText(text, voice.setSpeaking);
          }
        }
      } catch (cause) {
        const currentContext = contextRef.current;
        if (
          !controller.signal.aborted &&
          eventStateRef.current.request_id === started.requestId &&
          currentContext.sessionId === turnContext.sessionId &&
          currentContext.snapshotId === turnContext.snapshotId &&
          currentContext.version === turnContext.version
        ) {
          if (
            cause instanceof ApiError &&
            cause.code === "conflict" &&
            cause.detail !== TURN_STILL_PROCESSING_DETAIL
          ) {
            const cleared = { ...eventStateRef.current, events: [] };
            eventStateRef.current = cleared;
            setEventState(cleared);
          }
          if (cause instanceof ProviderUnavailableError) {
            setVoiceFallbackNotice(FALLBACK_NOTICE[cause.reason]);
          } else {
            setError(errorMessage(cause));
            options.onError?.(errorMessage(cause));
          }
        }
      } finally {
        if (eventStateRef.current.request_id === started.requestId) {
          controllerRef.current = null;
          setBusy(false);
          voice.setProcessing(false);
        }
      }
    },
    [session, profile, speechPlayer, voice.setProcessing, voice.setSpeaking, voice.setListening],
  );

  const submitText = useCallback(
    (rawText: string, image?: File, onAccepted?: () => void) => {
      const inputText = image ? `[Ảnh đính kèm] ${rawText.trim() || "Bạn đọc ảnh này giúp mình nhé."}` : rawText.trim();
      stopActiveVoice();
      return runTurn(inputText, (turnContext, signal, requestId) => {
        const cursor = workflowRef.current;
        const workflowFields =
          cursor?.session_id === turnContext.sessionId &&
          cursor.snapshot_id === turnContext.snapshotId &&
          cursor.base_version === turnContext.version
            ? { workflow_id: cursor.workflow_id, workflow_revision: cursor.workflow_revision }
            : {};
        const send = async () => {
          let id = conversationRef.current;
          if (!id) {
            const created = await api.createConversation(turnContext.token);
            id = created.id;
            if (signal.aborted) return Promise.reject(new DOMException("Aborted", "AbortError"));
            conversationRef.current = id;
            setConversationId(id);
            sessionStorage.setItem(`${CONVERSATION_STORAGE_KEY}.${turnContext.sessionId}`, id);
          }
          const attachment = image ? await api.uploadConversationImage(
            turnContext.token, id, turnContext.snapshotId, await image.arrayBuffer(), signal,
          ) : null;
          if (signal.aborted) throw new DOMException("Aborted", "AbortError");
          const response = await api.postConversationTurn(
            turnContext.token, id,
            { input_text: inputText, snapshot_id: turnContext.snapshotId, request_id: requestId,
              ...(attachment ? { attachment_id: attachment.attachment_id } : {}), ...workflowFields }, signal,
          );
          const saved = await api.listConversations(turnContext.token);
          setConversations(saved.conversations.map((item) => ({ id: item.id, title: item.title || "Cuộc trò chuyện" })));
          return response;
        };
        return send();
      }, { onAccepted });
    },
    [runTurn, stopActiveVoice],
  );

  const startVoiceTurn = useCallback(
    async (rawText: string): Promise<boolean> => {
      if (!session || !profile || busy || voice.voiceState !== "idle") return false;
      if (localVoiceEnabled()) void speechPlayer.unlock();
      stopActiveVoice();
      const inputText = rawText.trim();
      const cursor = workflowRef.current;
      const currentCursor =
        cursor?.session_id === session.session_id &&
        cursor.snapshot_id === profile.snapshot_id &&
        cursor.base_version === profile.version
          ? cursor
          : null;
      const connectController = new AbortController();
      voiceStartControllerRef.current = connectController;
      const adapterContext = {
        sessionId: session.session_id,
        snapshotId: profile.snapshot_id,
        token: session.token,
        workflowId: currentCursor?.workflow_id,
        workflowRevision: currentCursor?.workflow_revision,
        signal: connectController.signal,

      };

      voice.setProcessing(true);
      setError("");
      setVoiceFallbackNotice(null);
      try {
        const providerConfigured = localVoiceEnabled() || realtimeVoiceEnabled();
        const micPermission = providerConfigured
          ? "unknown"
          : await probeMicrophonePermission(connectController.signal);
        if (connectController.signal.aborted) return false;
        if (micPermission !== "unknown") voice.setPermission(micPermission);
        const { adapter, fallbackReason } = await selectVoiceAdapter(
          { providerConfigured, micPermission },
          adapterContext,
          () => localVoiceEnabled() ? new LocalSttProviderAdapter() : new RealtimeProviderAdapter(),
        );
        if (connectController.signal.aborted) {
          adapter.disconnect();
          return false;
        }
        voiceStartControllerRef.current = null;
        setVoiceFallbackNotice(fallbackReason ? FALLBACK_NOTICE[fallbackReason] : null);
        if (fallbackReason === "mic_permission_denied") voice.setPermission("denied");
        else if (fallbackReason === "mic_unavailable") voice.setPermission("unavailable");

        if (adapter.kind === "text-fallback") {
          voice.setProcessing(false);
          if (!inputText) {
            adapter.disconnect();
            return false;
          }
          try {
            await runTurn(inputText, (_turnContext, signal, requestId) =>
              adapter.sendUserTurn({ text: inputText, requestId }, signal),
            );
          } finally {
            adapter.disconnect();
          }
          return true;
        }

        const activeVoice = {
          adapter,
          unsubscribe: () => {},
          sessionId: session.session_id,
          snapshotId: profile.snapshot_id,
          version: profile.version,
        };
        activeVoiceRef.current = activeVoice;
        activeVoice.unsubscribe = adapter.subscribe((event) => {
          const current = contextRef.current;
          if (
            activeVoiceRef.current !== activeVoice ||
            current.sessionId !== activeVoice.sessionId ||
            current.snapshotId !== activeVoice.snapshotId ||
            current.version !== activeVoice.version
          ) {
            return;
          }
          if (event.type === "transcript.final" && event.text) {
            setMessages((previous) => [
              ...previous,
              { id: crypto.randomUUID(), role: "user", text: event.text ?? "" },
            ]);
          } else if (event.type === "turn.interrupted") {
            activeVoice.unsubscribe();
            activeVoiceRef.current = null;

            voice.setListening(false);
            voice.setProcessing(false);
            setVoiceFallbackNotice(FALLBACK_NOTICE.provider_disconnected);
          }
        });
        voice.setListening(true);
        return false;
      } catch (cause) {
        if (voiceStartControllerRef.current === connectController) voiceStartControllerRef.current = null;
        if (connectController.signal.aborted) return false;

        voice.setProcessing(false);
        const reason =
          cause instanceof Error && cause.name === "NotAllowedError"
            ? "mic_permission_denied"
            : "webrtc_connect_failed";
        setVoiceFallbackNotice(FALLBACK_NOTICE[reason]);
        voice.setPermission(reason === "mic_permission_denied" ? "denied" : "unknown");
        if (inputText) {
          await submitText(inputText);
          return true;
        }
        return false;
      }
    },
    [busy, profile, runTurn, session, speechPlayer, stopActiveVoice, submitText, voice, voice.voiceState],
  );

  const stopVoiceTurn = useCallback(async () => {
    const activeVoice = activeVoiceRef.current;
    if (!activeVoice || !session || !profile) return;
    voice.setProcessing(true);
    voice.setListening(false);
    try {
      await runTurn(
        "",
        (_turnContext, signal, requestId) => activeVoice.adapter.sendUserTurn({ text: "", requestId }, signal),
        { allowEmpty: true, speakAcceptedResponse: true },
      );
    } finally {
      if (activeVoiceRef.current === activeVoice) activeVoiceRef.current = null;
      activeVoice.unsubscribe();
      activeVoice.adapter.disconnect();

      voice.setListening(false);
      voice.setProcessing(false);
    }
  }, [profile, runTurn, session, voice]);

  const toggleCall = useCallback(() => {
    if (callRef.current) {
      callRef.current.close();
      return;
    }
    if (!duplexVoiceEnabled() || !session || !profile || busy) return;
    void speechPlayer.unlock();
    stopActiveVoice();
    const lifetime = new AbortController();
    let capture: Awaited<ReturnType<typeof openMicCapture>> | undefined;
    let microphoneStream: MediaStream | null = null;
    let muted = false;
    let microphoneSignal = false;
    let signalCheck: number | undefined;
    const close = () => {
      if (callRef.current?.close !== close) return;
      callRef.current = null;
      lifetime.abort();
      window.clearTimeout(deadline);
      window.clearTimeout(signalCheck);
      controllerRef.current?.abort();
      capture?.close();
      endpoint.reset();
      stopSpeech();
      voice.setProcessing(false);
      voice.setListening(false);

      setCallActive(false);
      setCallConnecting(false);
      setCallMuted(false);
      setCallAutomatic(false);
    };
    const endpoint = new VoiceEndpoint({
      silenceMs: 500,
      speechStartMs: 160,
      speechProbability: 0.65,
      continueProbability: 0.4,
      requireSpeechModel: true,
      onDetectionMode: (mode) => {
        if (lifetime.signal.aborted) return;
        setCallAutomatic(mode === "speech");
        setVoiceFallbackNotice(mode === "loading" ? "Đang chuẩn bị nhận diện giọng nói…"
          : mode === "manual" ? "Chưa bật được nhận diện giọng nói. Nói xong bấm Gửi ngay; tự gửi đang tắt để tránh nhận nhầm tiếng nền."
          : null);
      },
      onSpeechStart: () => {
        if (lifetime.signal.aborted || muted) return;
        controllerRef.current?.abort();
        stopSpeech();
        voice.setListening(true);
      },
      onUtterance: (pcm: ArrayBuffer) => {
        if (lifetime.signal.aborted || muted) return;
        void runTurn("", async (context, signal, requestId) => {
          const transcript = await transcribeVoice(context.token, pcm, signal);
          if (signal.aborted || lifetime.signal.aborted) throw new DOMException("Aborted", "AbortError");
          setVoiceFallbackNotice(null);
          setMessages((previous) => [...previous, { id: crypto.randomUUID(), role: "user", text: transcript }]);
          const cursor = workflowRef.current;
          const workflowFields =
            cursor?.session_id === context.sessionId && cursor.snapshot_id === context.snapshotId &&
            cursor.base_version === context.version
              ? { workflow_id: cursor.workflow_id, workflow_revision: cursor.workflow_revision }
              : {};
          let id = conversationRef.current;
          if (!id) {
            const created = await api.createConversation(context.token);
            if (signal.aborted || lifetime.signal.aborted) throw new DOMException("Aborted", "AbortError");
            id = created.id;
            conversationRef.current = id;
            setConversationId(id);
            sessionStorage.setItem(`${CONVERSATION_STORAGE_KEY}.${context.sessionId}`, id);
          }
          const result = await api.postConversationTurn(context.token, id, {
            input_text: transcript,
            snapshot_id: context.snapshotId,
            request_id: requestId,
            ...workflowFields,
          }, signal);
          if (!signal.aborted && !lifetime.signal.aborted) {
            const saved = await api.listConversations(context.token);
            if (!signal.aborted && !lifetime.signal.aborted && contextRef.current.sessionId === context.sessionId) {
              setConversations(saved.conversations.map((item) => ({ id: item.id, title: item.title || "Cuộc trò chuyện" })));
            }
          }
          return result;
        }, { allowEmpty: true, speakAcceptedResponse: true,
          onError: (message) => { if (!lifetime.signal.aborted) setVoiceFallbackNotice(message); },
        }).then(() => {
          if (!lifetime.signal.aborted) voice.setListening(true);
        });
      },
    });
    const deadline = window.setTimeout(close, 5 * 60_000);
    callRef.current = {
      close,
      send: () => {
        if (!muted && !endpoint.finish()) setVoiceFallbackNotice(CALL_NO_MIC_SIGNAL);
      },
      toggleMic: () => {
        if (!capture || lifetime.signal.aborted) return;
        muted = !muted;
        for (const track of microphoneStream?.getAudioTracks() ?? []) track.enabled = !muted;
        endpoint.discard();
        setCallMuted(muted);
        window.clearTimeout(signalCheck);
        setVoiceFallbackNotice(null);
      },
    };
    setVoiceFallbackNotice(null);
    setCallActive(true);
    setCallConnecting(true);
    setCallMuted(false);
    setCallAutomatic(false);
    voice.setProcessing(true);
    void endpoint.enableSilero(lifetime.signal);
    void openMicCapture({
      signal: lifetime.signal,
      onAudio: (samples, sampleRate) => {
        if (muted || lifetime.signal.aborted) return;
        if (!microphoneSignal && samples.some((sample) => Math.abs(sample) >= 0.005)) {
          microphoneSignal = true;
          window.clearTimeout(signalCheck);
          setVoiceFallbackNotice((notice) => notice === CALL_NO_MIC_SIGNAL ? null : notice);
        }
        endpoint.push(samples, sampleRate);
      },
      onMicrophoneStream: (stream) => { microphoneStream = stream; },
      onEnded: () => {
        if (lifetime.signal.aborted) return;
        close();
        setVoiceFallbackNotice("Mic đã ngắt kết nối. Kiểm tra thiết bị rồi bấm gọi lại.");
      },
    }).then((handle) => {
      if (lifetime.signal.aborted) {
        handle.close();
        return;
      }
      capture = handle;
      setCallConnecting(false);
      voice.setListening(true);
      if (!microphoneSignal) {
        signalCheck = window.setTimeout(() => {
          if (!lifetime.signal.aborted && !microphoneSignal) setVoiceFallbackNotice(CALL_NO_MIC_SIGNAL);
        }, 6_000);
      }
    }).catch((cause) => {
      if (lifetime.signal.aborted) return;
      close();
      const reason = cause instanceof ProviderUnavailableError ? cause.reason : "mic_unavailable";
      if (reason === "mic_permission_denied") {
        voice.setPermission("denied");
        setVoiceFallbackNotice("Mic đang bị chặn. Hãy cấp quyền mic cho trang này rồi bấm gọi lại.");
      } else {
        voice.setPermission("unavailable");
        setVoiceFallbackNotice(window.isSecureContext
          ? "Không mở được mic. Kiểm tra mic đang chọn trong trình duyệt rồi thử lại."
          : "Trang cần chạy trên localhost hoặc HTTPS để dùng mic.");
      }
    });
  }, [session, profile, busy, speechPlayer, stopActiveVoice, stopSpeech, voice, runTurn]);

  const sendCallUtterance = useCallback(() => callRef.current?.send(), []);
  const toggleCallMic = useCallback(() => callRef.current?.toggleMic(), []);
  const endCall = useCallback(() => callRef.current?.close(), []);
  const askFreeText = useCallback((text: string) => submitText(text), [submitText]);
  /** Hiển thị một cặp hỏi/đáp chỉ ở giao diện (chuyển tiền mô phỏng); không gửi server. */
  const addLocalExchange = useCallback((userText: string, assistantText: string) => {
    setMessages((previous) => [
      ...previous,
      { id: crypto.randomUUID(), role: "user", text: userText },
      { id: crypto.randomUUID(), role: "assistant", text: assistantText },
    ]);
  }, []);
  const askWithImage = useCallback(async (text: string, image: File) => {
    let accepted = false;
    await submitText(text, image, () => { accepted = true; });
    return accepted;
  }, [submitText]);

  const newConversation = useCallback(() => {
    controllerRef.current?.abort();
    stopActiveVoice();
    conversationRef.current = null;
    setConversationId(null);
    setMessages([]);
    setError("");
    if (sessionId) sessionStorage.removeItem(`${CONVERSATION_STORAGE_KEY}.${sessionId}`);
    const next = createEventReducerState(sessionId, snapshotId);
    eventStateRef.current = next;
    setEventState(next);
    workflowRef.current = null;
    writeWorkflowCursor(null);
  }, [sessionId, snapshotId, stopActiveVoice]);

  const openConversation = useCallback(async (id: string) => {
    if (!session) return;
    controllerRef.current?.abort();
    stopActiveVoice();
    const saved = await api.getConversation(session.token, id);
    conversationRef.current = id;
    setConversationId(id);
    setMessages(saved.messages ?? []);
    setError("");
    sessionStorage.setItem(`${CONVERSATION_STORAGE_KEY}.${session.session_id}`, id);
    const next = createEventReducerState(sessionId, snapshotId);
    eventStateRef.current = next;
    setEventState(next);
    workflowRef.current = null;
    writeWorkflowCursor(null);
  }, [session, sessionId, snapshotId, stopActiveVoice]);

  const deleteConversation = useCallback(async (id: string): Promise<boolean> => {
    if (!session || busy) return false;
    const owner = session.session_id;
    try {
      await api.deleteConversation(session.token, id);
      if (contextRef.current.sessionId !== owner) return true;
      setConversations((items) => items.filter((item) => item.id !== id));
      if (conversationRef.current === id) newConversation();
      return true;
    } catch {
      return false;
    }
  }, [session, busy, newConversation]);

  const clearWorkspace = useCallback(() => {
    stopActiveVoice();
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
  }, [sessionId, snapshotId, stopActiveVoice, voice.setProcessing]);

  const contextMatches =
    eventState.session_id === sessionId &&
    eventState.snapshot_id === snapshotId &&
    activeProfileVersion === profileVersion;
  return {
    messages: contextMatches ? messages : [],
    conversationId,
    conversations,
    newConversation,
    openConversation,
    deleteConversation,
    events: contextMatches ? eventState.events : [],
    busy: contextMatches && busy,
    error,
    askFreeText,
    addLocalExchange,
    askWithImage,
    startVoiceTurn,
    stopVoiceTurn,
    stopSpeech,
    callAvailable: duplexVoiceEnabled(),
    callActive,
    callConnecting,
    callMuted,
    callAutomatic,
    toggleCallMic,
    endCall,
    toggleCall,
    sendCallUtterance,
    voiceFallbackNotice,
    clearWorkspace,
  };
}
