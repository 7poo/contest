import { API_BASE_URL } from "../api/client";

const SAMPLE_RATE = 24_000;
const BLOCK_SAMPLES = SAMPLE_RATE / 10;
const MAX_QUEUED_BLOCKS = 8;
const START_LEAD_SECONDS = 0.025;
/** Spoken replies play a little faster than the model speaks; 1 is the original speed. */
export const PLAYBACK_RATE = 1.15;
const REQUEST_IDLE_MS = 15_000;
const AUDIO_UNLOCK_MS = 2_000;

export interface SpeechTurn {
  turn_id: number;
  snapshot_id: string;
}

export type SpeechPlaybackResult = "completed" | "stopped" | "unavailable";

interface Playback {
  controller: AbortController;
  reader?: ReadableStreamDefaultReader<Uint8Array>;
  sources: Map<AudioBufferSourceNode, ScheduledBlock>;
  nextStart: number;
  started: boolean;
}

interface ScheduledBlock {
  finish: () => void;
  done: Promise<void>;
}

/** Abort waiting even when an audio or stream promise has yet to settle. */
function boundedWait<T>(operation: Promise<T>, signal: AbortSignal, timeoutMs: number): Promise<T> {
  return new Promise((resolve, reject) => {
    const finish = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", abort);
    };
    const abort = () => {
      finish();
      reject(new Error("Speech playback stopped or timed out"));
    };
    const timer = setTimeout(abort, timeoutMs);
    signal.addEventListener("abort", abort, { once: true });
    operation.then(
      (value) => {
        finish();
        resolve(value);
      },
      () => {
        finish();
        reject(new Error("Speech playback failed"));
      },
    );
    if (signal.aborted) abort();
  });
}

/** One authenticated, cancelable queue of server-approved PCM speech. */
export class StreamingSpeechPlayer {
  private context?: AudioContext;
  private active?: Playback;

  /** Call directly in a click/tap handler to satisfy mobile autoplay policy. */
  async unlock(): Promise<boolean> {
    try {
      const AudioContextConstructor = window.AudioContext
        ?? (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!AudioContextConstructor) return false;
      this.context ??= new AudioContextConstructor();
      if (this.context.state !== "running") await this.context.resume();
      return this.context.state === "running";
    } catch {
      return false;
    }
  }

  async play(token: string, turn: SpeechTurn, onPlaying?: () => void): Promise<SpeechPlaybackResult> {
    this.stop();
    const playback: Playback = {
      controller: new AbortController(),
      sources: new Map(),
      nextStart: 0,
      started: false,
    };
    this.active = playback;
    const { signal } = playback.controller;
    try {
      const unlocked = await boundedWait(this.unlock(), signal, AUDIO_UNLOCK_MS);
      const context = this.context;
      if (!unlocked || !context || signal.aborted) throw new Error("Audio unavailable");

      const response = await boundedWait(fetch(API_BASE_URL + "/voice/speech", {
        method: "POST",
        headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
        body: JSON.stringify({ turn_id: turn.turn_id, snapshot_id: turn.snapshot_id }),
        redirect: "error",
        signal,
      }).then((response) => {
        if (signal.aborted) void response.body?.cancel().catch(() => undefined);
        return response;
      }), signal, REQUEST_IDLE_MS);
      const contentType = response.headers.get("Content-Type")?.split(";")[0].trim().toLowerCase();
      if (signal.aborted || !response.ok || contentType !== "application/octet-stream" || !response.body) {
        throw new Error("Speech stream unavailable");
      }

      const reader = response.body.getReader();
      playback.reader = reader;
      let pendingByte: number | undefined;
      let lastBlock: Promise<void> = Promise.resolve();
      while (!signal.aborted) {
        const { done, value } = await boundedWait(reader.read(), signal, REQUEST_IDLE_MS);
        if (done) break;
        let offset = 0;
        while (offset < value.length && !signal.aborted) {
          const sampleCount = Math.min(
            BLOCK_SAMPLES,
            Math.floor((value.length - offset + (pendingByte === undefined ? 0 : 1)) / 2),
          );
          if (sampleCount === 0) {
            pendingByte = value[offset];
            break;
          }
          while (playback.sources.size >= MAX_QUEUED_BLOCKS) {
            const oldest = playback.sources.values().next().value;
            if (oldest) await boundedWait(oldest.done, signal, REQUEST_IDLE_MS);
          }
          if (signal.aborted) return "stopped";

          const buffer = context.createBuffer(1, sampleCount, SAMPLE_RATE);
          const samples = buffer.getChannelData(0);
          for (let index = 0; index < sampleCount; index += 1) {
            const low = pendingByte ?? value[offset++];
            pendingByte = undefined;
            const word = low | (value[offset++] << 8);
            samples[index] = (word < 0x8000 ? word : word - 0x10000) / 0x8000;
          }
          lastBlock = this.schedule(playback, context, buffer);
          if (!playback.started) {
            playback.started = true;
            onPlaying?.();
          }
        }
      }
      if (signal.aborted) return "stopped";
      if (pendingByte !== undefined || !playback.started) throw new Error("Incomplete PCM stream");
      await boundedWait(lastBlock, signal, REQUEST_IDLE_MS);
      if (signal.aborted) return "stopped";
      this.active = undefined;
      return "completed";
    } catch {
      return signal.aborted ? "stopped" : "unavailable";
    } finally {
      if (this.active === playback) this.stop();
      playback.reader?.releaseLock();
    }
  }

  private schedule(playback: Playback, context: AudioContext, buffer: AudioBuffer): Promise<void> {
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.playbackRate.value = PLAYBACK_RATE;
    source.connect(context.destination);
    let finish!: () => void;
    const done = new Promise<void>((resolve) => {
      finish = () => {
        source.onended = null;
        source.disconnect();
        playback.sources.delete(source);
        resolve();
      };
    });
    source.onended = finish;
    playback.sources.set(source, { finish, done });
    const start = Math.max(playback.nextStart, context.currentTime + START_LEAD_SECONDS);
    source.start(start);
    playback.nextStart = start + buffer.duration / PLAYBACK_RATE;
    return done;
  }

  stop(): void {
    const playback = this.active;
    if (!playback) return;
    this.active = undefined;
    playback.controller.abort();
    void playback.reader?.cancel().catch(() => undefined);
    for (const [source, { finish }] of playback.sources) {
      try {
        source.stop();
      } catch {
        // A source may have failed before start; disconnect it either way.
      }
      finish();
    }
  }

  dispose(): void {
    this.stop();
    const context = this.context;
    this.context = undefined;
    if (context) void context.close().catch(() => undefined);
  }
}
