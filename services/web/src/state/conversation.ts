import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../api";
import type { PlanDraftResponse, UiEventEnvelope } from "../api";
import type { VoiceInputController } from "../voice/types";
import { createReplyPlayer } from "../voice/speech";
import { acceptEvent } from "./events";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
}

export interface SendOptions {
  /** The turn came from the mic: listen again after the reply (hands-free back-and-forth). */
  fromVoice?: boolean;
  heardAlternatives?: number[];
}

export interface ConversationState {
  messages: ChatMessage[];
  /** Workspace cards from the latest turn that produced any (already accepted). */
  cards: UiEventEnvelope[];
  busy: boolean;
  error: string;
  send: (text: string, options?: SendOptions) => Promise<void>;
  /** Barge-in: stop the spoken reply and drop any reply still on its way. */
  interrupt: () => void;
}

interface ConversationDeps {
  token: string | null;
  sessionId: string | null;
  snapshotId: string | null;
  voice: VoiceInputController;
  /** A `ui.draft` event: the assistant prepared a plan draft; the UI shows it for a confirm tap. */
  onDraft: (draft: PlanDraftResponse) => void;
}

function isPlanDraft(payload: unknown): payload is PlanDraftResponse {
  if (typeof payload !== "object" || payload === null) return false;
  const p = payload as Record<string, unknown>;
  return (
    typeof p.draft_id === "string" &&
    p.status === "pending" &&
    typeof p.base_snapshot_id === "string" &&
    typeof p.base_version === "number" &&
    typeof p.preview === "object" &&
    p.preview !== null
  );
}

function turnError(cause: unknown): string {
  if (cause instanceof ApiError) {
    if (cause.code === "rate_limited") return "Bạn hỏi nhanh quá — đợi một chút rồi thử lại.";
    if (cause.code === "unauthorized") return "Phiên đã hết hạn — hãy tải lại trang.";
  }
  return "Không gửi được câu hỏi lúc này. Hãy thử lại.";
}

/**
 * The conversation (docs/release-plan-ai.md A04–A06, FE F05/F07): every turn — typed or spoken —
 * goes to POST /agent/turns; the reply is shown and spoken; events are accepted only for the
 * current session/turn/snapshot. A newer turn or a mic tap cancels the older reply (its late
 * response is ignored), so a stale result never overwrites a newer one. Nothing here computes
 * money or saves anything: a plan draft still needs the user's confirm tap.
 */
export function useConversation({ token, sessionId, snapshotId, voice, onDraft }: ConversationDeps): ConversationState {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [cards, setCards] = useState<UiEventEnvelope[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const player = useMemo(createReplyPlayer, []);
  const seq = useRef(0);
  const inflight = useRef<AbortController | null>(null);
  const latest = useRef({ voice, onDraft });
  latest.current = { voice, onDraft };

  // A new profile snapshot makes every card computed on the old one stale (F05.4).
  useEffect(() => setCards([]), [snapshotId]);
  useEffect(() => () => player.stop(), [player]);

  const interrupt = useCallback(() => {
    seq.current += 1;
    inflight.current?.abort();
    inflight.current = null;
    player.stop();
    setBusy(false);
    latest.current.voice.setProcessing(false);
    latest.current.voice.setSpeaking(false);
  }, [player]);

  const send = useCallback(
    async (text: string, options: SendOptions = {}) => {
      const input = text.trim();
      if (!input || !token || !sessionId || !snapshotId) return;
      interrupt();
      const mine = seq.current;
      const controller = new AbortController();
      inflight.current = controller;
      setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: "user", text: input }]);
      setBusy(true);
      setError("");
      latest.current.voice.setProcessing(true);
      try {
        const reply = await api.postAgentTurn(
          token,
          {
            input_text: input.slice(0, 500),
            heard_alternatives_vnd: options.heardAlternatives?.slice(0, 3) ?? [],
            from_voice: options.fromVoice ?? false,
          },
          controller.signal,
        );
        if (mine !== seq.current) return; // the user already moved on
        const ctx = { sessionId, activeTurn: reply.turn_id, snapshotId };
        const accepted = reply.events.filter((event) => acceptEvent(event, ctx));
        for (const event of accepted) {
          if (event.type === "ui.draft" && isPlanDraft(event.payload)) latest.current.onDraft(event.payload);
        }
        const shown = accepted.filter((event) => event.type !== "ui.draft");
        if (shown.length > 0) setCards(shown);
        setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: "assistant", text: reply.assistant_text }]);
        setBusy(false);
        latest.current.voice.setProcessing(false);
        latest.current.voice.setSpeaking(true);
        await player.play(token, reply.turn_id, reply.speech_text);
        if (mine !== seq.current) return;
        latest.current.voice.setSpeaking(false);
        if (options.fromVoice) void latest.current.voice.listen();
      } catch (cause) {
        if (controller.signal.aborted || mine !== seq.current) return;
        setError(turnError(cause));
        setBusy(false);
        latest.current.voice.setProcessing(false);
      } finally {
        if (inflight.current === controller) inflight.current = null;
      }
    },
    [token, sessionId, snapshotId, interrupt, player],
  );

  return { messages, cards, busy, error, send, interrupt };
}
