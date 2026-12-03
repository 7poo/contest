import type { UiEventEnvelope } from "../api/types";
import { isAllowlistedUiComponentType } from "../components/workspace/registry";

/**
 * Browser port of `accept_event` in services/api/fintwin/events.py (F05.1): a UI event may
 * change the workspace only if it is schema v1, an allowlisted type, for this session, for the
 * turn the user is on now, and for the profile snapshot on screen. Anything else is stale or
 * foreign and is dropped without touching its payload.
 */
export interface EventContext {
  sessionId: string;
  activeTurn: number;
  snapshotId: string;
}

export function acceptEvent(event: UiEventEnvelope, ctx: EventContext): boolean {
  return (
    event.schema_version === 1 &&
    isAllowlistedUiComponentType(event.type) &&
    event.session_id === ctx.sessionId &&
    event.turn_id === ctx.activeTurn &&
    event.snapshot_id === ctx.snapshotId &&
    typeof event.payload === "object" &&
    event.payload !== null
  );
}
