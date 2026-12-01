import { ApiError, request } from "../api/client";
import { MAX_CAPTURE_SAMPLES } from "./micCapture";
import { ProviderUnavailableError } from "./providerAdapter";

const MAX_TRANSCRIPT_LENGTH = 2_000;

/** Send one finalized PCM16LE mono utterance to the authenticated local STT route. */
export async function transcribeVoice(token: string, pcm: ArrayBuffer, signal?: AbortSignal): Promise<string> {
  signal?.throwIfAborted();
  if (!pcm.byteLength || pcm.byteLength > MAX_CAPTURE_SAMPLES * 2 || pcm.byteLength % 2 !== 0) {
    throw new ProviderUnavailableError("provider_disconnected");
  }
  let response: { transcript?: unknown } | undefined;
  try {
    response = await request("/voice/transcribe", { token, rawBody: pcm, signal, timeoutMs: 20_000 });
  } catch (cause) {
    signal?.throwIfAborted();
    if (cause instanceof ApiError && (cause.status === 401 || cause.status === 429)) throw cause;
    if (cause instanceof ApiError && cause.status === 503) {
      throw new ProviderUnavailableError("no_provider_configured");
    }
    throw new ProviderUnavailableError("provider_disconnected");
  }
  signal?.throwIfAborted();
  const text = typeof response?.transcript === "string" ? response.transcript.trim() : "";
  if (!text || text.length > MAX_TRANSCRIPT_LENGTH) {
    throw new ProviderUnavailableError("provider_disconnected");
  }
  return text;
}
