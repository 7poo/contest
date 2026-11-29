import {
  ProviderUnavailableError,
  type AdapterConnectContext,
  type AdapterStatus,
  type NormalizedVoiceEvent,
  type VoiceProviderAdapter,
  type VoiceTurnResult,
  type VoiceUserTurnInput,
} from "./providerAdapter";

/**
 * Structural stub for a real realtime voice provider adapter
 * (GPT-Live/Gemini Live — see docs/architecture.md section 6). This class
 * exists only to satisfy the `VoiceProviderAdapter` interface so the switch
 * between "would use a real provider" and "uses the fallback adapter" in
 * `selectAdapter.ts` is a real branch, not a comment.
 *
 * It is NOT a working integration. `connect()` always rejects with
 * `ProviderUnavailableError("no_provider_configured")`: there is no
 * provider credential in this local environment (confirmed in HANDOFF.md),
 * no browser call to `/realtime/session` (that backend route is not
 * implemented — see docs/api-contract.md's "chưa triển khai" note), and no
 * WebRTC data channel anywhere in this repo. Do not read this file as
 * evidence that voice works; it is the opposite — an honest placeholder so
 * selection logic and tests have something concrete to call instead of a
 * TODO.
 */
export class UnavailableRealtimeAdapter implements VoiceProviderAdapter {
  readonly kind = "realtime-provider" as const;
  private _status: AdapterStatus = "idle";

  get status(): AdapterStatus {
    return this._status;
  }

  async connect(_context: AdapterConnectContext): Promise<void> {
    this._status = "unavailable";
    throw new ProviderUnavailableError(
      "no_provider_configured",
      "No realtime voice provider is configured in this environment (no credential, no /realtime/session route).",
    );
  }

  disconnect(): void {
    this._status = "closed";
  }

  async sendUserTurn(_input: VoiceUserTurnInput, _signal?: AbortSignal): Promise<VoiceTurnResult> {
    throw new ProviderUnavailableError("no_provider_configured", "sendUserTurn called without a connected provider.");
  }

  subscribe(_listener: (event: NormalizedVoiceEvent) => void): () => void {
    return () => {};
  }
}
