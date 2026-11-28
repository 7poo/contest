import { useCallback, useState } from "react";
import { api, ApiError } from "../api";
import type { Profile, SafeSpend } from "../api";
import { addDays, isIsoDate } from "./dates";
import type { MicDemoController } from "../voice/useMicDemo";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
}

export interface Suggestion {
  id: string;
  label: string;
  icon: string;
  horizonDays: number;
  prompt: string;
}

/**
 * Fixed demo prompts (the FE equivalent of the "Gợi ý Moni dành cho bạn"
 * chips in docs/design-ref/moni-greeting-suggestions.jpg). Each maps to a
 * real POST /tools/safe-to-spend call with a deterministic horizon_date —
 * nothing here is a canned financial answer; the number always comes back
 * from the server for the current snapshot.
 */
export const SUGGESTIONS: Suggestion[] = [
  { id: "month", label: "Mức chi an toàn tháng này", icon: "📅", horizonDays: 30, prompt: "Mình có thể chi an toàn bao nhiêu trong 30 ngày tới?" },
  { id: "quarter", label: "An toàn trong 3 tháng tới", icon: "📊", horizonDays: 90, prompt: "Mức chi an toàn trong 3 tháng tới là bao nhiêu?" },
  { id: "year", label: "Nhìn xa đến cuối năm sau", icon: "🧭", horizonDays: 365, prompt: "Số dư thấp nhất từ nay đến hết năm sau là bao nhiêu?" },
];

export interface ChatState {
  messages: ChatMessage[];
  workspace: SafeSpend | null;
  busy: boolean;
  error: string;
  ask: (horizonDate: string, promptText: string) => Promise<void>;
  askSuggestion: (suggestion: Suggestion, asOf: string) => Promise<void>;
  askFreeText: (text: string, asOf: string) => Promise<void>;
  /** Drops the current workspace card. Used after a profile draft commits
   * (F03.4) since that result's `snapshot_id` is now stale. */
  clearWorkspace: () => void;
}

/**
 * Demo transcript + workspace state for F02. This is intentionally NOT the
 * F05 event reducer (accept_event / turn & snapshot staleness) — there is no
 * voice/agent event stream yet to validate. It wraps the one real read-only
 * tool the backend exposes today (`/tools/safe-to-spend`) behind a chat UI,
 * and ties the mic's processing/speaking states to that real request instead
 * of a timer.
 */
export function useDemoChat(profile: Profile | null, token: string | null, voice: MicDemoController): ChatState {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [workspace, setWorkspace] = useState<SafeSpend | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const ask = useCallback(
    async (horizonDate: string, promptText: string) => {
      if (!token || !profile || busy) return;
      const userMessage: ChatMessage = { id: crypto.randomUUID(), role: "user", text: promptText };
      setMessages((prev) => [...prev, userMessage]);
      setBusy(true);
      setError("");
      voice.setProcessing(true);
      try {
        const result = await api.safeToSpend(token, horizonDate);
        if (result.snapshot_id !== profile.snapshot_id) {
          setError("Hồ sơ đã thay đổi. Hãy tải lại trang trước khi hỏi tiếp.");
          return;
        }
        const vnd = (amount: number) => new Intl.NumberFormat("vi-VN").format(amount) + " đ";
        const reply =
          result.shortfall_vnd > 0
            ? `Đến ${result.horizon_date}, bạn đang thiếu ${vnd(result.shortfall_vnd)} so với sàn dự phòng.`
            : `Đến ${result.horizon_date}, bạn có thể chi an toàn tối đa ${vnd(result.available_vnd)} mà vẫn giữ sàn dự phòng.`;
        setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: "assistant", text: reply }]);
        setWorkspace(result);
        voice.setSpeaking(true);
        window.setTimeout(() => voice.setSpeaking(false), Math.min(4000, 900 + reply.length * 18));
      } catch (cause) {
        const message =
          cause instanceof ApiError && cause.code === "invalid"
            ? "Ngày hỏi phải từ ngày hồ sơ trở đi."
            : "Không tính được lúc này. Hãy thử lại.";
        setError(message);
        setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: "assistant", text: message }]);
      } finally {
        setBusy(false);
        voice.setProcessing(false);
      }
    },
    [token, profile, busy, voice],
  );

  const askSuggestion = useCallback(
    (suggestion: Suggestion, asOf: string) => ask(addDays(asOf, suggestion.horizonDays), suggestion.prompt),
    [ask],
  );

  const askFreeText = useCallback(
    (text: string, asOf: string) => {
      const trimmed = text.trim();
      if (!trimmed) return Promise.resolve();
      // Free text is not yet routed through a real agent/tool router (that is
      // F07's /agent/turns). As a transparent stand-in, an explicit date in
      // the message is used as the horizon; anything else defaults to +30
      // days so the demo still calls the real tool rather than fabricating
      // a reply.
      const horizon = isIsoDate(trimmed) ? trimmed : addDays(asOf, 30);
      return ask(horizon, trimmed);
    },
    [ask],
  );

  const clearWorkspace = useCallback(() => setWorkspace(null), []);

  return { messages, workspace, busy, error, ask, askSuggestion, askFreeText, clearWorkspace };
}
