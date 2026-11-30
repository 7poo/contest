import type { MicPermissionState } from "./types";
import { TextFallbackAdapter } from "./fallbackAdapter";
import { RealtimeProviderAdapter } from "./realtimeProviderAdapter";
import {
  ProviderUnavailableError,
  type AdapterConnectContext,
  type FallbackReason,
  type VoiceProviderAdapter,
} from "./providerAdapter";

export interface SelectAdapterInputs {
  /** Whether a real provider is even configured to try (env flag only — never a secret, see api/client.ts's VITE_* convention). */
  providerConfigured: boolean;
  micPermission: MicPermissionState;
}

export interface SelectedAdapter {
  adapter: VoiceProviderAdapter;
  /** null only when a real provider adapter actually connected; never true in this slice. */
  fallbackReason: FallbackReason | null;
}

export type CreateRealtimeAdapter = () => VoiceProviderAdapter;

const defaultCreateRealtimeAdapter: CreateRealtimeAdapter = () => new RealtimeProviderAdapter();

/**
 * The explicit, testable switch between "would use a real provider
 * adapter" and "uses the text fallback adapter". Every branch here is a
 * real decision a reviewer can unit test, not an implicit default.
 *
 * Order of checks mirrors how a user actually hits this in the UI: mic
 * permission is decided by the browser before any provider connection is
 * attempted, so a denied/unavailable mic short-circuits straight to
 * fallback without ever trying to connect a provider. Only once a mic is
 * available do we check whether a provider is configured at all, and only
 * then do we attempt `connect()`, which is where a WebRTC failure would
 * surface for a real adapter.
 */
export async function selectVoiceAdapter(
  inputs: SelectAdapterInputs,
  context: AdapterConnectContext,
  createRealtimeAdapter: CreateRealtimeAdapter = defaultCreateRealtimeAdapter,
): Promise<SelectedAdapter> {
  const fallback = async (reason: FallbackReason): Promise<SelectedAdapter> => {
    const adapter = new TextFallbackAdapter();
    await adapter.connect(context);
    return { adapter, fallbackReason: reason };
  };

  if (inputs.micPermission === "denied") return fallback("mic_permission_denied");
  if (inputs.micPermission === "unavailable") return fallback("mic_unavailable");
  if (!inputs.providerConfigured) return fallback("no_provider_configured");

  const realtime = createRealtimeAdapter();
  try {
    await realtime.connect(context);
    return { adapter: realtime, fallbackReason: null };
  } catch (cause) {
    realtime.disconnect();
    if (context.signal?.aborted) throw cause;
    const reason = cause instanceof ProviderUnavailableError ? cause.reason : "webrtc_connect_failed";
    return fallback(reason);
  }
}
