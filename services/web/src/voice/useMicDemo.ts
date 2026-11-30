import { useCallback, useEffect, useRef, useState } from "react";
import type { MicPermissionState, VoiceState } from "./types";

/** UI state and local-only mic metering for the active voice adapter. */
export interface MicDemoController {
  voiceState: VoiceState;
  permission: MicPermissionState;
  /** Normalized, in-memory microphone activity (0 = quiet, 1 = loud). */
  voiceLevel: number;
  setMicrophoneStream: (stream: MediaStream | null) => void;
  setPermission: (permission: MicPermissionState) => void;
  setListening: (value: boolean) => void;
  setProcessing: (value: boolean) => void;
  setSpeaking: (value: boolean) => void;
}

export function useMicDemo(): MicDemoController {
  const [voiceState, setVoiceState] = useState<VoiceState>("idle");
  const [permission, setPermission] = useState<MicPermissionState>("unknown");
  const [voiceLevel, setVoiceLevel] = useState(0);
  const audioContextRef = useRef<AudioContext | null>(null);
  const sourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const animationFrameRef = useRef<number | null>(null);

  const stopAudioMeter = useCallback(() => {
    if (animationFrameRef.current !== null) {
      window.cancelAnimationFrame(animationFrameRef.current);
      animationFrameRef.current = null;
    }
    try {
      sourceRef.current?.disconnect();
      analyserRef.current?.disconnect();
    } catch {
      // A browser may already have disconnected the graph during teardown.
    }
    sourceRef.current = null;
    analyserRef.current = null;
    const context = audioContextRef.current;
    audioContextRef.current = null;
    if (context && context.state !== "closed") void context.close();
    setVoiceLevel(0);
  }, []);

  const setMicrophoneStream = useCallback(
    (stream: MediaStream | null) => {
      stopAudioMeter();
      if (!stream || !("AudioContext" in window)) return;
      try {
        const context = new AudioContext();
        audioContextRef.current = context;
        void context.resume();
        const source = context.createMediaStreamSource(stream);
        const analyser = context.createAnalyser();
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = 0.78;
        source.connect(analyser);
        sourceRef.current = source;
        analyserRef.current = analyser;
        const samples = new Uint8Array(analyser.fftSize);

        const readLevel = () => {
          analyser.getByteTimeDomainData(samples);
          let sum = 0;
          for (const sample of samples) {
            const centered = (sample - 128) / 128;
            sum += centered * centered;
          }
          const rms = Math.sqrt(sum / samples.length);
          setVoiceLevel(Math.min(1, Math.max(0, (rms - 0.018) * 9)));
          animationFrameRef.current = window.requestAnimationFrame(readLevel);
        };
        readLevel();
      } catch {
        stopAudioMeter();
      }
    },
    [stopAudioMeter],
  );

  useEffect(() => () => stopAudioMeter(), [stopAudioMeter]);

  const setListening = useCallback((value: boolean) => {
    setVoiceState((current) => {
      if (value) return "listening";
      return current === "listening" ? "idle" : current;
    });
    if (value) setPermission("granted");
  }, []);

  const setProcessing = useCallback((value: boolean) => {
    setVoiceState((current) => {
      if (value) return "processing";
      return current === "processing" ? "idle" : current;
    });
  }, []);

  const setSpeaking = useCallback((value: boolean) => {
    setVoiceState((current) => {
      if (value) return "speaking";
      return current === "speaking" ? "idle" : current;
    });
  }, []);

  return {
    voiceState,
    permission,
    voiceLevel,
    setMicrophoneStream,
    setPermission,
    setListening,
    setProcessing,
    setSpeaking,
  };
}
