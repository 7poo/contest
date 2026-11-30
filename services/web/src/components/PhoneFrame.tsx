import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import Mascot from "./Mascot";
import type { VoiceState } from "../voice/types";

/**
 * Decorative device frame. On a wide (desktop) viewport this wraps the app
 * in a phone-shaped shell (see the `min-width: 900px` block in app.css); on
 * an actual phone the extra markup below renders unstyled and inert.
 * Everything here is `aria-hidden` — it carries no information a screen
 * reader user needs, only the visual frame.
 */
interface PhoneFrameProps {
  children: ReactNode;
  voiceState?: VoiceState;
  voiceLevel?: number;
}

export default function PhoneFrame({ children, voiceState = "idle", voiceLevel = 0 }: PhoneFrameProps) {
  const time = useStatusBarClock();
  const voiceActive = voiceState !== "idle";
  const indicatorStyle = { "--voice-level": Math.max(0, Math.min(1, voiceLevel)) } as CSSProperties;

  return (
    <div className="phone-frame">
      <div className="phone-frame-screen">
        <div className="phone-frame-statusbar" aria-hidden="true">
          <span className="phone-frame-time">{time}</span>
          <span className="phone-frame-icons">
            <SignalIcon />
            <WifiIcon />
            <BatteryIcon />
          </span>
        </div>
        <div className="phone-frame-island" aria-hidden="true" />
        {voiceActive && (
          <div
            className={"phone-frame-voice-indicator phone-frame-voice-indicator--" + voiceState}
            style={indicatorStyle}
            aria-hidden="true"
          >
            <span className="voice-indicator-bars">
              <span />
              <span />
              <span />
            </span>
            <Mascot size={26} mood={voiceState} />
          </div>
        )}
        {children}
        <div className="phone-frame-home" aria-hidden="true" />
      </div>
    </div>
  );
}

function useStatusBarClock() {
  const [time, setTime] = useState(() => formatClock(new Date()));
  useEffect(() => {
    const id = window.setInterval(() => setTime(formatClock(new Date())), 15_000);
    return () => window.clearInterval(id);
  }, []);
  return time;
}

function formatClock(date: Date): string {
  return date.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit", hour12: false });
}

function SignalIcon() {
  return (
    <svg viewBox="0 0 20 12" width="16" height="11" fill="currentColor" aria-hidden="true">
      <rect x="0" y="7" width="3" height="5" rx="0.6" />
      <rect x="5.5" y="5" width="3" height="7" rx="0.6" />
      <rect x="11" y="2.5" width="3" height="9.5" rx="0.6" />
      <rect x="16.5" y="0" width="3" height="12" rx="0.6" />
    </svg>
  );
}

function WifiIcon() {
  return (
    <svg
      viewBox="0 0 20 14"
      width="15"
      height="11"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      aria-hidden="true"
    >
      <path d="M2 5.2a12 12 0 0 1 16 0" />
      <path d="M5.2 8.4a7.4 7.4 0 0 1 9.6 0" />
      <circle cx="10" cy="11.6" r="1.1" fill="currentColor" stroke="none" />
    </svg>
  );
}

function BatteryIcon() {
  return (
    <svg viewBox="0 0 26 13" width="22" height="11" aria-hidden="true">
      <rect x="0.5" y="0.5" width="21" height="12" rx="3" fill="none" stroke="currentColor" strokeWidth="1" opacity="0.6" />
      <rect x="2" y="2" width="16" height="9" rx="2" fill="currentColor" />
      <rect x="22.5" y="4" width="2" height="5" rx="1" fill="currentColor" opacity="0.6" />
    </svg>
  );
}
