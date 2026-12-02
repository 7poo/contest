import { request } from "./client";
import type { VoiceTranscribeResponse } from "./types";

/**
 * POST /voice/transcribe — send one recorded utterance (16 kHz PCM16 WAV from
 * src/voice/wav.ts) and get a Vietnamese transcript back. Audio is not stored
 * server-side. 503 means the server has no voice model; fall back to typing.
 */
export function transcribeVoice(
  token: string,
  wav: ArrayBuffer,
  signal?: AbortSignal,
): Promise<VoiceTranscribeResponse> {
  return request<VoiceTranscribeResponse>("/voice/transcribe", {
    method: "POST",
    token,
    rawBody: { data: wav, contentType: "audio/wav" },
    signal,
    timeoutMs: 30_000,
  });
}
