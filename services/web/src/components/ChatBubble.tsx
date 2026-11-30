import Mascot from "./Mascot";
import type { ChatMessage } from "../state/conversation";

interface ChatBubbleProps {
  message: ChatMessage;
}

export default function ChatBubble({ message }: ChatBubbleProps) {
  const isUser = message.role === "user";
  return (
    <div className={"chat-row " + (isUser ? "chat-row--user" : "chat-row--assistant")}>
      {!isUser && <Mascot size={32} />}
      <p className={"chat-bubble " + (isUser ? "chat-bubble--user" : "chat-bubble--assistant")}>
        {message.text}
      </p>
    </div>
  );
}
