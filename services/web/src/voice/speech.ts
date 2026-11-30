import { ApiError } from "../api/client";
import { speakTurn } from "../api/agent";

/**
 * Plays the assistant's reply out loud.
 *
 * 1. Server voice (POST /agent/speak): Vietnamese TTS of the reply the server wrote for the
 *    latest turn.
 * 2. If the server has no engine (503), the browser's own Vietnamese voice, if it has one.
 * 3. Otherwise nothing is spoken; the reply is still on screen.
 *
 * `stop()` cuts the reply off at once (barge-in: the user taps the mic or sends a new turn).
 */
export interface ReplyPlayer {
  /** Resolves when playback ends, is stopped, or nothing could be played. */
  play: (token: string, turnId: number, speechText: string) => Promise<void>;
  stop: () => void;
}

function browserVietnameseVoice(): SpeechSynthesisVoice | null {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return null;
  return window.speechSynthesis.getVoices().find((v) => v.lang.toLowerCase().startsWith("vi")) ?? null;
}

export function createReplyPlayer(): ReplyPlayer {
  let serverVoice = true; // flips off after a 503 so we don't ask again every turn
  let audio: HTMLAudioElement | null = null;
  let url: string | null = null;
  let controller: AbortController | null = null;
  let finish: (() => void) | null = null;

  const cleanup = () => {
    if (audio) {
      audio.onended = audio.onerror = null;
      audio.pause();
    }
    if (url) URL.revokeObjectURL(url);
    audio = null;
    url = null;
  };

  const stop = () => {
    controller?.abort();
    controller = null;
    cleanup();
    if (typeof window !== "undefined" && "speechSynthesis" in window) window.speechSynthesis.cancel();
    const done = finish;
    finish = null;
    done?.();
  };

  const play = (token: string, turnId: number, speechText: string) => {
    stop();
    return new Promise<void>((resolve) => {
      finish = resolve;
      const end = () => {
        if (finish === resolve) {
          finish = null;
          cleanup();
          resolve();
        }
      };
      const fallback = () => {
        const voice = browserVietnameseVoice();
        if (!voice || finish !== resolve) return end();
        const utterance = new SpeechSynthesisUtterance(speechText);
        utterance.voice = voice;
        utterance.lang = voice.lang;
        utterance.onend = end;
        utterance.onerror = end;
        window.speechSynthesis.speak(utterance);
      };
      if (!serverVoice) return fallback();
      const abort = new AbortController();
      controller = abort;
      speakTurn(token, turnId, abort.signal)
        .then((blob) => {
          if (finish !== resolve) return;
          url = URL.createObjectURL(blob);
          audio = new Audio(url);
          audio.onended = end;
          audio.onerror = end;
          void audio.play().catch(end);
        })
        .catch((cause) => {
          if (abort.signal.aborted) return;
          if (cause instanceof ApiError && cause.status === 503) serverVoice = false;
          if (cause instanceof ApiError && cause.status === 409) return end(); // a newer turn exists
          fallback();
        });
    });
  };

  return { play, stop };
}
