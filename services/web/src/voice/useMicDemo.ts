import { useCallback, useEffect, useRef, useState } from "react";
import type { MicPermissionState, VoiceState } from "./types";

/**
 * Demo-only mic affordance for F02.3. There is no speech-to-text pipeline
 * wired in yet (that's F07, which needs the realtime provider adapter and
 * `/realtime/session` from BE B08 — see docs/release-plan-fe.md). What this
 * hook does for real: requests the actual `getUserMedia` microphone
 * permission (a genuine browser prompt, not a mock) and reflects the actual
 * granted/denied/unavailable outcome, then immediately releases the track —
 * so the permission UX is real even though recognition isn't wired yet.
 *
 * "listening" only lasts as long as the mic stream is actually open.
 * "processing"/"speaking" are driven by the caller's real async work (see
 * state/chat.ts), never by an arbitrary timer standing in for pending work.
 */
export interface MicDemoController {
  voiceState: VoiceState;
  permission: MicPermissionState;
  muted: boolean;
  toggleMute: () => void;
  /**
   * Opens the mic (real permission prompt), holds briefly, then releases it.
   * Resolves with the permission outcome so a caller (InputBar's mic button,
   * wired in F07) can decide what to do next — e.g. hand it to
   * `selectVoiceAdapter()` — without reading `permission` off a stale
   * closure from the render that triggered the tap.
   */
  tapMic: () => Promise<MicPermissionState>;
  setProcessing: (value: boolean) => void;
  setSpeaking: (value: boolean) => void;
}

export function useMicDemo(): MicDemoController {
  const [voiceState, setVoiceState] = useState<VoiceState>("idle");
  const [permission, setPermission] = useState<MicPermissionState>("unknown");
  const [muted, setMuted] = useState(false);
  const streamRef = useRef<MediaStream | null>(null);

  useEffect(
    () => () => {
      streamRef.current?.getTracks().forEach((track) => track.stop());
    },
    [],
  );

  const toggleMute = useCallback(() => setMuted((value) => !value), []);

  const tapMic = useCallback(async (): Promise<MicPermissionState> => {
    if (muted || voiceState !== "idle") return permission;
    if (!navigator.mediaDevices?.getUserMedia) {
      setPermission("unavailable");
      return "unavailable";
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      setPermission("granted");
      setVoiceState("listening");
      await new Promise((resolve) => setTimeout(resolve, 900));
      return "granted";
    } catch {
      setPermission("denied");
      return "denied";
    } finally {
      streamRef.current?.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
      setVoiceState((current) => (current === "listening" ? "idle" : current));
    }
  }, [muted, voiceState, permission]);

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

  return { voiceState, permission, muted, toggleMute, tapMic, setProcessing, setSpeaking };
}
