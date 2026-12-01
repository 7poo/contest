import { api } from "../api";
import type {
  AdapterConnectContext,
  AdapterStatus,
  NormalizedVoiceEvent,
  VoiceProviderAdapter,
  VoiceTurnResult,
  VoiceUserTurnInput,
} from "./providerAdapter";

/**
 * The one concrete adapter this slice ships: no real audio, no provider
 * connection, no mic dependency. It routes every turn through the existing
 * `POST /agent/turns` text gateway (same bearer, same snapshot, same
 * validated response shape state/eventReducer.ts already checks) — the
 * identical path F07.3 already uses for typed text. This is the path that
 * must work with zero provider credentials.
 *
 * It does not call any stale-turn logic itself: superseding an in-flight
 * turn is the caller's job (state/chat.ts's `beginEventTurn` /
 * `acceptAgentTurnResponse`), exactly as it already is for plain text
 * input. Routing voice fallback through a *different* set of rules than
 * text would silently break the "reject stale (session_id, turn_id,
 * snapshot_id)" invariant for one of the two paths.
 */
export class TextFallbackAdapter implements VoiceProviderAdapter {
  readonly kind = "text-fallback" as const;
  private _status: AdapterStatus = "idle";
  private context: AdapterConnectContext | null = null;
  private listeners = new Set<(event: NormalizedVoiceEvent) => void>();

  get status(): AdapterStatus {
    return this._status;
  }

  async connect(context: AdapterConnectContext): Promise<void> {
    this.context = context;
    this._status = "connected";
  }

  disconnect(): void {
    this.context = null;
    this._status = "closed";
    this.listeners.clear();
  }

  async sendUserTurn(input: VoiceUserTurnInput, signal?: AbortSignal): Promise<VoiceTurnResult> {
    if (!this.context) throw new Error("TextFallbackAdapter.sendUserTurn called before connect()");
    const { token, snapshotId, workflowId, workflowRevision } = this.context;
    this.emit({ type: "turn.started", text: input.text });
    this.emit({ type: "transcript.final", text: input.text });
    const response = await api.postAgentTurn(
      token,
      {
        input_text: input.text,
        snapshot_id: snapshotId,
        ...(input.requestId ? { request_id: input.requestId } : {}),
        ...(workflowId && workflowRevision !== undefined
          ? { workflow_id: workflowId, workflow_revision: workflowRevision }
          : {}),
      },
      signal,
    );
    this.emit({ type: "tool.completed", turnId: response.turn_id });
    return response;
  }

  subscribe(listener: (event: NormalizedVoiceEvent) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  private emit(event: NormalizedVoiceEvent): void {
    for (const listener of this.listeners) listener(event);
  }
}
