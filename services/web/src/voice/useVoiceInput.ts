import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import { transcribeVoice } from "../api/voice";
import type { MicPermissionState, VoiceInputController, VoiceState, VoiceTranscript } from "./types";
import { concatChunks, downsample, encodeWav, peak, TARGET_RATE } from "./wav";

/** Server caps uploads at 30 s; stop a little earlier so the WAV always fits. */
export const MAX_RECORD_MS = 28_000;
const MIN_RECORD_S = 0.3;
/** End of turn: this much quiet after speech stops the recording on its own. */
export const END_SILENCE_MS = 900;
/** Hands-free listening gives up quietly if nobody speaks within this time. */
export const NO_SPEECH_MS = 7_000;
const MIN_SPEECH_RMS = 0.012;

function rms(chunk: Float32Array): number {
  let sum = 0;
  for (let i = 0; i < chunk.length; i += 1) sum += chunk[i] * chunk[i];
  return Math.sqrt(sum / Math.max(1, chunk.length));
}

const MIC_CONSTRAINTS: MediaStreamConstraints = {
  // Browser DSP is free and runs before our VAD/STT: echo cancel stops the
  // assistant's own speech being transcribed, noise suppression helps STT.
  audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
};

interface Recorder {
  stream: MediaStream;
  context: AudioContext;
  source: MediaStreamAudioSourceNode;
  processor: ScriptProcessorNode;
  chunks: Float32Array[];
  startedAt: number;
}

export function voiceErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 503) return "Máy chủ chưa bật nhận dạng giọng nói — hãy gõ câu hỏi.";
    if (error.status === 413) return "Đoạn ghi âm quá dài — hãy nói ngắn hơn 30 giây.";
    if (error.status === 415 || error.status === 422) return "Không đọc được đoạn ghi âm — thử lại nhé.";
    return error.message;
  }
  return "Không nhận dạng được giọng nói — thử lại hoặc gõ câu hỏi.";
}

/**
 * Tap-to-talk voice input via the server STT fallback (POST /voice/transcribe).
 *
 * Tap once to listen, tap again (or wait MAX_RECORD_MS) to stop. The recording
 * is downsampled to 16 kHz PCM16 WAV in the browser and sent once; the reply's
 * transcript is exposed as `lastTranscript` for the input bar to *prefill* —
 * it is never auto-sent, because a transcript is untrusted input that the user
 * should see (especially amounts) before it becomes a question.
 *
 * ScriptProcessorNode is deprecated but universally available and needs no
 * separate worklet module; at 4096 frames it is fine for a single short utterance.
 */
export function useVoiceInput(token: string | null): VoiceInputController {
  const [voiceState, setVoiceState] = useState<VoiceState>("idle");
  const [permission, setPermission] = useState<MicPermissionState>("unknown");
  const [muted, setMuted] = useState(false);
  const [lastTranscript, setLastTranscript] = useState<VoiceTranscript | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [elapsedMs, setElapsedMs] = useState(0);
  const recorder = useRef<Recorder | null>(null);
  const timers = useRef<{ tick?: number; cap?: number }>({});
  const counter = useRef(0);
  const inflight = useRef<AbortController | null>(null);
  const stopRef = useRef<() => void>(() => undefined);
  const cancelRef = useRef<() => void>(() => undefined);

  const release = useCallback(() => {
    window.clearInterval(timers.current.tick);
    window.clearTimeout(timers.current.cap);
    timers.current = {};
    const rec = recorder.current;
    recorder.current = null;
    if (!rec) return null;
    rec.processor.onaudioprocess = null;
    rec.source.disconnect();
    rec.processor.disconnect();
    rec.stream.getTracks().forEach((track) => track.stop());
    void rec.context.close().catch(() => undefined);
    return rec;
  }, []);

  useEffect(
    () => () => {
      release();
      inflight.current?.abort();
    },
    [release],
  );

  const stopAndTranscribe = useCallback(async () => {
    const rec = release();
    if (!rec) return;
    const samples = downsample(concatChunks(rec.chunks), rec.context.sampleRate);
    if (samples.length < MIN_RECORD_S * TARGET_RATE) {
      setVoiceState("idle");
      setError("Bạn nói ngắn quá — giữ mic lâu hơn một chút.");
      return;
    }
    if (!token) {
      setVoiceState("idle");
      setError("Chưa có phiên làm việc — hãy bắt đầu phiên trước.");
      return;
    }
    const quiet = peak(samples) < 0.02;
    setVoiceState("processing");
    const controller = new AbortController();
    inflight.current = controller;
    try {
      const result = await transcribeVoice(token, encodeWav(samples), controller.signal);
      if (!result.speech_detected || !result.transcript) {
        setError(
          quiet
            ? "Mic thu được rất nhỏ — thử nói gần mic hơn."
            : "Không nghe rõ giọng nói — thử lại hoặc gõ câu hỏi.",
        );
      } else {
        counter.current += 1;
        setLastTranscript({ ...result, id: counter.current });
      }
    } catch (cause) {
      if (!controller.signal.aborted) setError(voiceErrorMessage(cause));
    } finally {
      inflight.current = null;
      setVoiceState((current) => (current === "processing" ? "idle" : current));
    }
  }, [release, token]);

  const start = useCallback(async () => {
    if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === "undefined") {
      setPermission("unavailable");
      return;
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia(MIC_CONSTRAINTS);
    } catch {
      setPermission("denied");
      return;
    }
    setPermission("granted");
    setError(null);
    const context = new AudioContext();
    const source = context.createMediaStreamSource(stream);
    const processor = context.createScriptProcessor(4096, 1, 1);
    const chunks: Float32Array[] = [];
    const startedAt = performance.now();
    // Simple end-pointing so a spoken turn ends by itself, like talking to a person: the noise
    // floor is learnt from the first chunks, speech is energy well above it, and a pause of
    // END_SILENCE_MS after speech closes the turn. Tapping the mic still stops it at any time.
    let floor = Infinity;
    let heardSpeech = false;
    let lastVoiceMs = 0;
    processor.onaudioprocess = (event) => {
      const chunk = new Float32Array(event.inputBuffer.getChannelData(0));
      chunks.push(chunk);
      const level = rms(chunk);
      const now = performance.now() - startedAt;
      if (now < 300) floor = Math.min(floor, level);
      const threshold = Math.max(MIN_SPEECH_RMS, (Number.isFinite(floor) ? floor : 0) * 3);
      if (level > threshold) {
        heardSpeech = true;
        lastVoiceMs = now;
      }
      if (heardSpeech && now - lastVoiceMs > END_SILENCE_MS) stopRef.current();
      else if (!heardSpeech && now > NO_SPEECH_MS) cancelRef.current();
    };
    source.connect(processor);
    processor.connect(context.destination); // required for Chrome to run the node; output is silent
    recorder.current = { stream, context, source, processor, chunks, startedAt };
    setElapsedMs(0);
    setVoiceState("listening");
    timers.current.tick = window.setInterval(() => setElapsedMs(performance.now() - startedAt), 200);
    timers.current.cap = window.setTimeout(() => void stopAndTranscribe(), MAX_RECORD_MS);
  }, [stopAndTranscribe]);

  stopRef.current = () => void stopAndTranscribe();
  cancelRef.current = () => {
    // nobody spoke: end the hands-free turn quietly instead of sending silence
    if (release()) setVoiceState("idle");
  };

  const tapMic = useCallback(async () => {
    if (muted) return;
    if (voiceState === "listening") return stopAndTranscribe();
    if (voiceState === "processing") return;
    return start(); // idle, or speaking: the caller stops the reply first (barge-in)
  }, [muted, start, stopAndTranscribe, voiceState]);

  const listen = useCallback(async () => {
    if (muted || recorder.current) return;
    return start();
  }, [muted, start]);

  const toggleMute = useCallback(() => {
    setMuted((value) => {
      if (!value && recorder.current) {
        release(); // muting while listening discards the recording
        setVoiceState("idle");
      }
      return !value;
    });
  }, [release]);

  const setProcessing = useCallback((value: boolean) => {
    setVoiceState((current) => {
      if (value) return current === "listening" ? current : "processing";
      return current === "processing" ? "idle" : current;
    });
  }, []);

  const setSpeaking = useCallback((value: boolean) => {
    setVoiceState((current) => {
      if (value) return current === "listening" ? current : "speaking";
      return current === "speaking" ? "idle" : current;
    });
  }, []);

  return {
    voiceState,
    permission,
    muted,
    toggleMute,
    tapMic,
    setProcessing,
    setSpeaking,
    lastTranscript,
    error,
    elapsedMs,
    listen,
  };
}
