import { useEffect, useRef, useState } from "react";
import type { VoiceState } from "../voice/types";

interface Props {
  state: VoiceState;
  connecting: boolean;
  muted: boolean;
  automatic?: boolean;
  busy: boolean;
  notice: string | null;
  onEnd?: () => void;
  onToggleMic?: () => void;
  onSend?: () => void;
  onStopSpeech?: () => void;
}

/** Continuous voice has its own controls; status describes actual capture/playback. */
export default function VoiceCallPanel({ state, connecting, muted, automatic = true, busy, notice, onEnd, onToggleMic, onSend, onStopSpeech }: Props) {
  const [seconds, setSeconds] = useState(0);
  const endRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    endRef.current?.focus({ preventScroll: true });
    const started = Date.now();
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const phase = connecting ? "connecting" : muted ? "muted" : state === "speaking" ? "speaking" : busy || state === "processing" ? "processing" : "listening";
  const labels = {
    connecting: ["Đang mở mic", "Cho phép sử dụng micro khi trình duyệt hỏi."],
    listening: ["Đang nghe bạn", automatic ? "Nói tự nhiên. Ngừng một nhịp để gửi câu hỏi." : "Nói xong bấm Gửi ngay. Tự gửi đang tạm tắt."],
    processing: ["Đang xử lý", "Mình đang xử lý câu hỏi vừa nhận được."],
    speaking: ["FinTwin đang trả lời", automatic ? "Bạn có thể nói để ngắt, hoặc bấm Dừng đọc." : "Bấm Dừng đọc để ngắt câu trả lời."],
    muted: ["Mic đang tắt", "Bạn vẫn nghe được trả lời. Bật mic khi muốn nói tiếp."],
  };
  const [title, hint] = labels[phase];
  const elapsed = `${Math.floor(seconds / 60).toString().padStart(2, "0")}:${(seconds % 60).toString().padStart(2, "0")}`;
  return <section className={`voice-call voice-call--${phase}`} aria-label="Trò chuyện bằng giọng nói">
    <div className="voice-call-head">
      <span><span className="voice-call-dot" /> Trò chuyện giọng nói</span>
      <span className="voice-call-timer" title="Phiên tự kết thúc sau 5 phút">{elapsed}<span> / 05:00</span></span>
    </div>
    <div className="voice-call-body">
      <div className="voice-call-orb" aria-hidden="true"><CallMic muted={muted} /></div>
      <div role="status" aria-live="polite"><h2>{title}</h2><p>{hint}</p></div>
    </div>
    {notice && <p className="voice-call-notice" role="status">{notice}</p>}
    <div className="voice-call-actions">
      <button type="button" className="voice-call-control" disabled={connecting} aria-pressed={muted}
        aria-label={muted ? "Bật mic" : "Tắt mic"} onClick={onToggleMic}>
        <CallMic muted={muted} /><span>{muted ? "Bật mic" : "Tắt mic"}</span>
      </button>
      {state === "speaking" ? <button type="button" className="voice-call-control" onClick={onStopSpeech}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="2" /></svg><span>Dừng đọc</span>
      </button> : <button type="button" className="voice-call-control" disabled={phase !== "listening"} onClick={onSend}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 14-7-4 14-3-6-7-1Z" /></svg><span>Gửi ngay</span>
      </button>}
      <button ref={endRef} type="button" className="voice-call-control voice-call-end" aria-label="Kết thúc cuộc gọi" onClick={onEnd}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 15v-4c4-4 12-4 16 0v4h-5v-3H9v3H4Z" /></svg><span>Kết thúc</span>
      </button>
    </div>
    <p className="voice-call-foot">Tự kết thúc sau 5 phút · Nội dung hiện trong chat</p>
  </section>;
}

function CallMic({ muted }: { muted: boolean }) {
  return <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <rect x="8" y="3" width="8" height="12" rx="4" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6" />
    {muted && <path d="m3 3 18 18" />}
  </svg>;
}
