import { useEffect, useRef } from "react";
import ChatBubble from "./ChatBubble";
import type { ChatMessage } from "../state/conversation";

interface TranscriptViewProps {
  messages: ChatMessage[];
}

/**
 * Transcript is render-only, in-memory UI state (docs/release-plan-fe.md's
 * state table: "Transcript chỉ hiển thị tạm, không lưu mặc định") — nothing
 * here is persisted to storage or sent anywhere beyond the tool calls that
 * already produced each assistant message.
 */
export default function TranscriptView({ messages }: TranscriptViewProps) {
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    // jsdom (unit tests) doesn't implement scrollIntoView; feature-detect
    // rather than skipping the effect in test mode.
    endRef.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length]);

  if (messages.length === 0) return null;

  return (
    <section className="transcript" aria-label="Lịch sử hội thoại" aria-live="polite">
      {messages.map((message) => (
        <ChatBubble key={message.id} message={message} />
      ))}
      <div ref={endRef} />
    </section>
  );
}
