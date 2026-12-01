import { api } from "../api";
import { encodePcm16, MAX_CAPTURE_SAMPLES, openMicCapture, PcmResampler, type MicCapture } from "./micCapture";
import {
  ProviderUnavailableError,
  type AdapterConnectContext,
  type AdapterStatus,
  type NormalizedVoiceEvent,
  type VoiceProviderAdapter,
  type VoiceTurnResult,
  type VoiceUserTurnInput,
} from "./providerAdapter";
import { transcribeVoice } from "./voiceInput";

const defaultDependencies = { openMicCapture, transcribeVoice, postAgentTurn: api.postAgentTurn };

/** One push-to-talk capture; agent writes and structured events use the regular turn API. */
export class LocalSttProviderAdapter implements VoiceProviderAdapter {
  readonly kind = "local-stt-provider";
  private currentStatus: AdapterStatus = "idle";
  private context: AdapterConnectContext | null = null;
  private capture: MicCapture | undefined;
  private lifetime: AbortController | undefined;
  private removeContextAbort: (() => void) | undefined;
  private chunks: Float32Array[] = [];
  private capturedSamples = 0;
  private listeners = new Set<(event: NormalizedVoiceEvent) => void>();

  constructor(private readonly dependencies = defaultDependencies) {}

  get status(): AdapterStatus {
    return this.currentStatus;
  }

  async connect(context: AdapterConnectContext): Promise<void> {
    if (this.currentStatus !== "idle") throw new ProviderUnavailableError("provider_disconnected");
    context.signal?.throwIfAborted();
    this.currentStatus = "connecting";
    const lifetime = new AbortController();
    this.lifetime = lifetime;
    const onAbort = () => this.disconnect();
    context.signal?.addEventListener("abort", onAbort, { once: true });
    this.removeContextAbort = () => context.signal?.removeEventListener("abort", onAbort);
    const resampler = new PcmResampler();
    try {
      const capture = await this.dependencies.openMicCapture({
        signal: lifetime.signal,
        onMicrophoneStream: context.onMicrophoneStream,
        onEnded: () => {
          for (const listener of this.listeners) listener({ type: "turn.interrupted" });
          this.disconnect();
          this.currentStatus = "unavailable";
        },
        onAudio: (samples, sampleRate) => {
          if (lifetime.signal.aborted || this.capturedSamples >= MAX_CAPTURE_SAMPLES) return;
          const chunk = resampler.push(samples, sampleRate).subarray(0, MAX_CAPTURE_SAMPLES - this.capturedSamples);
          this.chunks.push(chunk);
          this.capturedSamples += chunk.length;
          if (this.capturedSamples >= MAX_CAPTURE_SAMPLES) this.capture?.close();
        },
      });
      if (lifetime.signal.aborted) capture.close();
      lifetime.signal.throwIfAborted();
      this.capture = capture;
      this.context = context;
      this.currentStatus = "connected";
    } catch (cause) {
      this.disconnect();
      context.signal?.throwIfAborted();
      this.currentStatus = "unavailable";
      throw cause;
    }
  }

  disconnect(): void {
    this.removeContextAbort?.();
    this.removeContextAbort = undefined;
    this.lifetime?.abort();
    this.lifetime = undefined;
    this.capture?.close();
    this.capture = undefined;
    this.context = null;
    this.chunks = [];
    this.listeners.clear();
    this.currentStatus = "closed";
  }

  async sendUserTurn(input: VoiceUserTurnInput, signal?: AbortSignal): Promise<VoiceTurnResult> {
    const context = this.context;
    const lifetime = this.lifetime;
    const capture = this.capture;
    if (!context || !lifetime || !capture) throw new ProviderUnavailableError("provider_disconnected");

    this.capture = undefined;
    capture.close();
    const pcm = encodePcm16(this.chunks);
    this.chunks = [];
    const turnSignal = signal ? AbortSignal.any([signal, lifetime.signal]) : lifetime.signal;
    turnSignal.throwIfAborted();
    const transcript = await this.dependencies.transcribeVoice(context.token, pcm, turnSignal);
    turnSignal.throwIfAborted();
    for (const listener of this.listeners) listener({ type: "transcript.final", text: transcript });
    turnSignal.throwIfAborted();
    const { workflowId, workflowRevision } = context;
    return this.dependencies.postAgentTurn(
      context.token,
      {
        input_text: transcript,
        snapshot_id: context.snapshotId,
        request_id: input.requestId ?? crypto.randomUUID(),
        ...(workflowId && workflowRevision !== undefined
          ? { workflow_id: workflowId, workflow_revision: workflowRevision }
          : {}),
      },
      turnSignal,
    );
  }

  subscribe(listener: (event: NormalizedVoiceEvent) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}
