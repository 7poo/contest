import { ProviderUnavailableError } from "./providerAdapter";
import captureProcessorUrl from "./pcmCaptureProcessor.js?url&no-inline";
import type { SileroVad } from "./sileroVad";

export const PCM_SAMPLE_RATE = 16_000;
export const MAX_CAPTURE_SAMPLES = 30 * PCM_SAMPLE_RATE;

interface MicCaptureOptions {
  signal?: AbortSignal;
  onAudio(samples: Float32Array, sampleRate: number): void;
  onMicrophoneStream?(stream: MediaStream | null): void;
  onEnded?(): void;
}

export interface MicCapture {
  close(): void;
}

export async function openMicCapture(options: MicCaptureOptions): Promise<MicCapture> {
  const { signal } = options;
  signal?.throwIfAborted();
  if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === "undefined") {
    throw new ProviderUnavailableError("mic_unavailable");
  }

  let stream: MediaStream | undefined;
  let context: AudioContext | undefined;
  let source: MediaStreamAudioSourceNode | undefined;
  let highPass: BiquadFilterNode | undefined;
  let processor: AudioWorkletNode | undefined;
  let closed = false;
  let exposed = false;

  function ended() {
    close();
    options.onEnded?.();
  }

  function close() {
    if (closed) return;
    closed = true;
    signal?.removeEventListener("abort", close);
    if (processor) {
      processor.port.onmessage = null;
      processor.port.close();
      processor.removeEventListener("processorerror", ended);
      processor.disconnect();
    }
    source?.disconnect();
    highPass?.disconnect();
    for (const track of stream?.getTracks() ?? []) {
      track.removeEventListener("ended", ended);
      track.stop();
    }
    if (context && context.state !== "closed") void context.close().catch(() => {});
    if (exposed) options.onMicrophoneStream?.(null);
  }

  signal?.addEventListener("abort", close, { once: true });
  try {
    // Create and resume in the user gesture, before waiting on permission.
    context = new AudioContext();
    const resume = context.resume();
    void resume.catch(() => {});
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (closed) for (const track of stream.getTracks()) track.stop();
    signal?.throwIfAborted();
    await Promise.all([
      resume,
      context.audioWorklet.addModule(captureProcessorUrl),
    ]);
    signal?.throwIfAborted();
    const sampleRate = context.sampleRate;
    source = context.createMediaStreamSource(stream);
    highPass = context.createBiquadFilter();
    highPass.type = "highpass";
    highPass.frequency.value = 80;
    highPass.Q.value = Math.SQRT1_2;
    processor = new AudioWorkletNode(context, "fintwin-pcm-capture", {
      channelCount: 1,
      channelCountMode: "explicit",
    });
    processor.port.onmessage = ({ data }: MessageEvent<Float32Array>) => {
      if (!closed) options.onAudio(data, sampleRate);
    };
    processor.addEventListener("processorerror", ended);
    for (const track of stream.getAudioTracks()) {
      if (track.readyState === "ended") throw new ProviderUnavailableError("mic_unavailable");
      track.addEventListener("ended", ended, { once: true });
    }
    // The worklet only emits PCM through its port. Its output is silent.
    source.connect(highPass);
    highPass.connect(processor);
    processor.connect(context.destination);
    exposed = true;
    options.onMicrophoneStream?.(stream);
    return { close };
  } catch (cause) {
    close();
    signal?.throwIfAborted();
    const denied = cause instanceof DOMException &&
      (cause.name === "NotAllowedError" || cause.name === "SecurityError");
    throw new ProviderUnavailableError(denied ? "mic_permission_denied" : "mic_unavailable");
  }
}

/** Average each output sample's interval, preserving partial intervals across chunks. */
export class PcmResampler {
  private consumed = 0;
  private sum = 0;
  private sampleRate = 0;

  push(samples: Float32Array, sampleRate: number): Float32Array {
    if (this.sampleRate !== sampleRate) {
      this.reset();
      this.sampleRate = sampleRate;
    }
    if (sampleRate === PCM_SAMPLE_RATE) return samples;
    const result = new Float32Array(Math.floor((this.consumed + samples.length * PCM_SAMPLE_RATE) / sampleRate));
    let written = 0;
    for (const sample of samples) {
      let remaining = PCM_SAMPLE_RATE;
      while (remaining > 0) {
        const take = Math.min(sampleRate - this.consumed, remaining);
        this.sum += sample * take;
        this.consumed += take;
        remaining -= take;
        if (this.consumed === sampleRate) {
          result[written++] = this.sum / sampleRate;
          this.consumed = 0;
          this.sum = 0;
        }
      }
    }
    return result;
  }

  reset(): void {
    this.consumed = 0;
    this.sum = 0;
  }
}

export function encodePcm16(chunks: readonly Float32Array[]): ArrayBuffer {
  const length = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const encoded = new ArrayBuffer(length * 2);
  const view = new DataView(encoded);
  let offset = 0;
  for (const chunk of chunks) {
    for (const sample of chunk) {
      const clipped = Math.max(-1, Math.min(1, sample));
      view.setInt16(offset, Math.round(clipped * (clipped < 0 ? 32768 : 32767)), true);
      offset += 2;
    }
  }
  return encoded;
}

interface VoiceEndpointOptions {
  onSpeechStart?(): void;
  onUtterance(pcm: ArrayBuffer): void;
  /** Normalized RMS amplitude. */
  speechThreshold?: number;
  /** Minimum consecutive speech and trailing silence in ms. */
  speechStartMs?: number;
  silenceMs?: number;
  requireSpeechModel?: boolean;
  speechProbability?: number;
  continueProbability?: number;
  onDetectionMode?(mode: "loading" | "speech" | "manual"): void;
}

const FRAME_SAMPLES = 512;
const FRAME_MS = FRAME_SAMPLES * 1_000 / PCM_SAMPLE_RATE;
const PRE_ROLL_FRAMES = Math.ceil(240 / FRAME_MS);
const MAX_CAPTURE_FRAMES = Math.floor(MAX_CAPTURE_SAMPLES / FRAME_SAMPLES);
const MANUAL_WINDOW_FRAMES = Math.floor(12_000 / FRAME_MS);
const MAX_SILERO_BACKLOG = 12;

/** Segment continuous audio with Silero when ready and RMS when Silero is unavailable. */
export class VoiceEndpoint {
  private readonly resampler = new PcmResampler();
  private readonly threshold: number;
  private readonly startFrames: number;
  private readonly silenceFrames: number;
  private frame = new Float32Array(FRAME_SAMPLES);
  private frameOffset = 0;
  private preRoll: Float32Array[] = [];
  private utterance: Float32Array[] | null = null;
  private recentFrames: Float32Array[] = [];
  private speech = 0;
  private silence = 0;
  private silero: SileroVad | undefined;
  private removeSileroAbort: (() => void) | undefined;
  private sileroActive = false;
  private pendingFrame: Float32Array | undefined;
  private discardedFrame: Float32Array | undefined;
  private queuedFrames: Float32Array[] = [];
  private generation = 0;

  constructor(private readonly options: VoiceEndpointOptions) {
    this.threshold = options.speechThreshold ?? 0.018;
    this.startFrames = Math.min(PRE_ROLL_FRAMES, Math.max(1, Math.ceil((options.speechStartMs ?? 100) / FRAME_MS)));
    this.silenceFrames = Math.max(1, Math.ceil((options.silenceMs ?? 600) / FRAME_MS));
  }

  async enableSilero(signal: AbortSignal): Promise<boolean> {
    if (signal.aborted) return false;
    this.options.onDetectionMode?.("loading");
    const generation = this.generation;
    try {
      const { openSileroVad } = await import("./sileroVad");
      const vad = await openSileroVad(signal);
      if (signal.aborted || this.generation !== generation || this.silero) {
        vad.dispose();
        return false;
      }
      this.silero = vad;
      const reset = () => this.reset();
      signal.addEventListener("abort", reset, { once: true });
      this.removeSileroAbort = () => signal.removeEventListener("abort", reset);
      this.options.onDetectionMode?.("speech");
      return true;
    } catch {
      if (!signal.aborted && this.generation === generation) this.options.onDetectionMode?.("manual");
      return false;
    }
  }

  push(samples: Float32Array, sampleRate: number): void {
    const resampled = this.resampler.push(samples, sampleRate);
    for (let offset = 0; offset < resampled.length;) {
      const take = Math.min(resampled.length - offset, FRAME_SAMPLES - this.frameOffset);
      this.frame.set(resampled.subarray(offset, offset + take), this.frameOffset);
      this.frameOffset += take;
      offset += take;
      if (this.frameOffset === FRAME_SAMPLES) {
        const frame = this.frame;
        this.frame = new Float32Array(FRAME_SAMPLES);
        this.frameOffset = 0;
        this.recentFrames.push(frame);
        if (this.recentFrames.length > MANUAL_WINDOW_FRAMES) this.recentFrames.shift();
        this.classifyFrame(frame);
      }
    }
  }

  reset(): void {
    this.resampler.reset();
    this.frameOffset = 0;
    this.clearUtterance();
    this.recentFrames = [];
    this.stopSilero();
  }

  /** Drop a partial turn without destroying a warmed speech detector (e.g. mic mute). */
  discard(): void {
    this.resampler.reset();
    this.frameOffset = 0;
    this.clearUtterance();
    this.recentFrames = [];
    this.discardedFrame = this.pendingFrame;
    this.queuedFrames = [];
    this.silero?.reset();
  }

  /** Send the current segment, or the last few seconds if onset was missed. */
  finish(): boolean {
    const active = this.utterance;
    const pending = this.pendingFrame && this.pendingFrame !== this.discardedFrame ? [this.pendingFrame] : [];
    const frames = active ? [...active, ...pending, ...this.queuedFrames] : [...this.recentFrames];
    if (this.frameOffset) frames.push(this.frame.subarray(0, this.frameOffset));
    if (!active && !frames.some((frame) => frame.some((sample) => Math.abs(sample) >= 0.005))) return false;

    this.discardedFrame = this.pendingFrame;
    this.queuedFrames = [];
    this.silero?.reset();
    this.frameOffset = 0;
    this.emitUtterance(frames.slice(0, MAX_CAPTURE_FRAMES));
    return true;
  }

  private stopSilero(): void {
    this.generation++;
    this.removeSileroAbort?.();
    this.removeSileroAbort = undefined;
    this.silero?.dispose();
    this.silero = undefined;
    this.sileroActive = false;
    this.pendingFrame = undefined;
    this.discardedFrame = undefined;
    this.queuedFrames = [];
  }

  private classifyFrame(frame: Float32Array): void {
    if (!this.silero && this.options.requireSpeechModel) {
      this.acceptFrame(frame, false);
      return;
    }
    if (!this.silero || (!this.sileroActive && (this.utterance || this.speech > 0))) {
      this.acceptFrame(frame, this.isLoud(frame));
      return;
    }
    this.sileroActive = true;
    this.queuedFrames.push(frame);
    if (this.queuedFrames.length === MAX_SILERO_BACKLOG) {
      this.fallBackToRms();
    } else if (!this.pendingFrame) {
      void this.drainSilero(this.silero);
    }
  }

  private async drainSilero(vad: SileroVad): Promise<void> {
    const generation = this.generation;
    while (this.queuedFrames.length && this.generation === generation) {
      const frame = this.queuedFrames.shift()!;
      this.pendingFrame = frame;
      let probability: number;
      try {
        probability = await vad.score(frame);
      } catch {
        if (this.generation === generation) this.fallBackToRms();
        return;
      }
      if (this.generation !== generation) return;
      this.pendingFrame = undefined;
      if (frame === this.discardedFrame) {
        this.discardedFrame = undefined;
        continue;
      }
      this.acceptFrame(frame, probability >= (this.utterance
        ? this.options.continueProbability ?? 0.35 : this.options.speechProbability ?? 0.5));
    }
  }

  private fallBackToRms(): void {
    const frames = this.pendingFrame && this.pendingFrame !== this.discardedFrame
      ? [this.pendingFrame, ...this.queuedFrames]
      : this.queuedFrames;
    this.stopSilero();
    this.options.onDetectionMode?.("manual");
    if (this.options.requireSpeechModel) {
      this.clearUtterance();
      return;
    }
    const generation = this.generation;
    for (const frame of frames) {
      if (generation !== this.generation) break;
      this.acceptFrame(frame, this.isLoud(frame));
    }
  }

  private clearUtterance(): void {
    this.utterance = null;
    this.preRoll = [];
    this.speech = 0;
    this.silence = 0;
  }

  private emitUtterance(frames: Float32Array[]): void {
    this.clearUtterance();
    this.recentFrames = [];
    this.options.onUtterance(encodePcm16(frames));
  }

  private isLoud(frame: Float32Array): boolean {
    const energy = frame.reduce((sum, sample) => sum + sample * sample, 0);
    return energy >= this.threshold ** 2 * FRAME_SAMPLES;
  }

  private acceptFrame(frame: Float32Array, speaking: boolean): void {
    if (this.utterance) {
      this.utterance.push(frame);
      this.silence = speaking ? 0 : this.silence + 1;
      if (this.silence >= this.silenceFrames || this.utterance.length >= MAX_CAPTURE_FRAMES) {
        this.emitUtterance(this.utterance);
      }
      return;
    }
    this.preRoll.push(frame);
    if (this.preRoll.length > PRE_ROLL_FRAMES) this.preRoll.shift();
    this.speech = speaking ? this.speech + 1 : 0;
    if (this.speech >= this.startFrames) {
      this.utterance = this.preRoll;
      this.preRoll = [];
      this.options.onSpeechStart?.();
    }
  }
}
