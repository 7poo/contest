import type { ReactNode } from "react";
import CashflowPanel from "./CashflowPanel";
import ComparisonTable from "./ComparisonTable";
import ToolFailedCard from "./ToolFailedCard";
import PlaceholderCard from "./PlaceholderCard";

/**
 * F04.1: the closed component registry. This is the FE's one allowlist for
 * rendering a structured "UI event" (today, only the demo trigger in
 * `useLiveWorkspaceDemo.ts`; later, a real `/agent/turns`/realtime event —
 * F05). It mirrors `services/api/fintwin/events.py`'s `UI_TYPES` exactly
 * (same 5 strings) and `docs/api-contract.md`'s allowlist line — any type
 * outside this fixed set is rejected before its payload is ever touched,
 * and nothing here ever renders raw HTML/JS from a server/model response
 * (every entry is a typed React component, not `dangerouslySetInnerHTML`).
 */
export const ALLOWLISTED_UI_TYPES = [
  "ui.cashflow",
  "ui.comparison",
  "ui.draft",
  "plan.committed",
  "tool.failed",
] as const;

export type UiComponentType = (typeof ALLOWLISTED_UI_TYPES)[number];

/**
 * A structured UI event to render. This is intentionally smaller than the
 * backend's full `UiEventEnvelope` (`schema_version`, `session_id`,
 * `turn_id`, `tool_call_id`, `snapshot_id`) — rejecting a *stale* envelope
 * by turn/snapshot is F05's event reducer, which needs a real active-turn
 * tracker this slice does not build (there is no voice/text event stream
 * yet to validate). `type` allowlisting is the piece F04.1 asks for, and it
 * stands alone from turn/snapshot staleness checking.
 */
export interface UiComponentEvent {
  type: string;
  payload: unknown;
  /** Local React key only; not part of any wire contract. */
  key: string;
}

export function isAllowlistedUiComponentType(type: unknown): type is UiComponentType {
  return typeof type === "string" && (ALLOWLISTED_UI_TYPES as readonly string[]).includes(type);
}

const REGISTRY: Record<UiComponentType, (payload: unknown, key: string) => ReactNode> = {
  "ui.cashflow": (payload, key) => <CashflowPanel key={key} payload={payload} />,
  "ui.comparison": (payload, key) => <ComparisonTable key={key} payload={payload} />,
  "ui.draft": (_payload, key) => <PlaceholderCard key={key} type="ui.draft" />,
  "plan.committed": (_payload, key) => <PlaceholderCard key={key} type="plan.committed" />,
  "tool.failed": (payload, key) => <ToolFailedCard key={key} payload={payload} />,
};

export interface RenderedUiComponentEvent {
  rendered: ReactNode | null;
  /** False means `event.type` was outside the allowlist and nothing was rendered. */
  accepted: boolean;
}

/**
 * The one entry point callers use to turn a `UiComponentEvent` into
 * renderable React output. `event.type` is checked against the closed
 * allowlist *before* `event.payload` is passed to anything — a disallowed
 * type is rejected outright (no fallback renderer that might echo
 * attacker-controlled text into the DOM).
 */
export function renderUiComponentEvent(event: UiComponentEvent): RenderedUiComponentEvent {
  if (!isAllowlistedUiComponentType(event.type)) {
    return { rendered: null, accepted: false };
  }
  return { rendered: REGISTRY[event.type](event.payload, event.key), accepted: true };
}
