import { isToolFailedPayload } from "./payloads";

interface ToolFailedCardProps {
  payload: unknown;
}

/**
 * Renderer for the allowlisted `tool.failed` type. Only ever renders a
 * plain-text message through React (never `dangerouslySetInnerHTML`, never
 * an attribute built from the payload) — per AGENTS.md, a server/model
 * payload is untrusted input and must never be rendered as raw HTML/JS.
 */
export default function ToolFailedCard({ payload }: ToolFailedCardProps) {
  const message = isToolFailedPayload(payload) ? payload.message : "Yêu cầu không thực hiện được.";
  return (
    <div className="panel workspace-card" role="alert">
      <p className="warning">
        <span aria-hidden="true">⚠ </span>
        {message}
      </p>
    </div>
  );
}
