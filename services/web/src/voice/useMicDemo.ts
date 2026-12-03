import { useCallback, useState } from "react";
import type { MicPermissionState, VoiceState } from "./types";

/** UI state for the active voice adapter. */
export interface MicDemoController {
  voiceState: VoiceState;
  permission: MicPermissionState;
  setPermission: (permission: MicPermissionState) => void;
  setListening: (value: boolean) => void;
  setProcessing: (value: boolean) => void;
  setSpeaking: (value: boolean) => void;
}

export function useMicDemo(): MicDemoController {
  const [voiceState, setVoiceState] = useState<VoiceState>("idle");
  const [permission, setPermission] = useState<MicPermissionState>("unknown");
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
    setPermission,
    setListening,
    setProcessing,
    setSpeaking,
  };
}
