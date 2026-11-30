import { useId, useState } from "react";
import type { VoiceInputController } from "../voice/types";

interface InputBarProps {
  voice: VoiceInputController;
  busy: boolean;
  disabled: boolean;
  onSubmitText: (text: string) => void;
  /** Barge-in: stop the assistant's spoken reply before the mic opens. */
  onInterrupt: () => void;
}

const STATE_LABEL: Record<string, string> = {
  idle: "Sẵn sàng",
  listening: "Đang nghe…",
  processing: "Đang xử lý…",
  speaking: "Đang trả lời… (bấm mic để ngắt lời)",
};

/**
 * Fixed text/mic bar (F02.3, F07). Tap the mic and talk: the turn ends by itself after a
 * short pause (or tap again), the words go to the assistant as one conversation turn, and
 * after a spoken reply the mic opens again for the next turn. Tapping the mic while the
 * assistant speaks cuts it off. Typing works the same way through the same backend. Mic and
 * send buttons meet the >=44x44px tap target floor (F02.4).
 */
export default function InputBar({ voice, busy, disabled, onSubmitText, onInterrupt }: InputBarProps) {
  const [text, setText] = useState("");
  const inputId = useId();
  const statusId = useId();

  function submit() {
    if (!text.trim() || disabled) return;
    onSubmitText(text);
    setText("");
  }

  function tapMic() {
    if (voice.voiceState === "speaking" || voice.voiceState === "processing") onInterrupt();
    void voice.tapMic();
  }

  const micLabel =
    voice.voiceState === "listening"
      ? "Dừng và gửi"
      : voice.voiceState === "speaking"
        ? "Ngắt lời và nói"
        : voice.muted
          ? "Mic đang tắt tiếng"
          : "Bắt đầu nói";

  return (
    <div className="input-bar">
      <span className="demo-badge input-bar-badge">Dữ liệu demo</span>
      <div className="input-bar-row">
        <label htmlFor={inputId} className="visually-hidden">
          Nhập câu hỏi cho trợ lý
        </label>
        <input
          id={inputId}
          type="text"
          placeholder={disabled ? "Đang kết nối…" : "Hỏi về tài chính của bạn…"}
          value={text}
          disabled={disabled}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") submit();
          }}
          aria-describedby={statusId}
        />
        <button
          type="button"
          className="icon-button"
          aria-pressed={voice.muted}
          aria-label={voice.muted ? "Bật tiếng mic" : "Tắt tiếng mic"}
          onClick={voice.toggleMute}
        >
          {voice.muted ? "🔇" : "🔊"}
        </button>
        <button
          type="button"
          className={"icon-button mic-button mic-button--" + voice.voiceState}
          aria-label={micLabel}
          disabled={disabled || voice.muted}
          onClick={tapMic}
        >
          🎙️
        </button>
        <button type="button" disabled={disabled || !text.trim()} aria-busy={busy} onClick={submit}>
          Gửi
        </button>
      </div>
      <p id={statusId} className="voice-status" role="status">
        {STATE_LABEL[voice.voiceState]}
        {voice.voiceState === "listening" && ` · ${Math.floor(voice.elapsedMs / 1000)}s — tự gửi khi bạn ngừng nói`}
        {voice.voiceState === "idle" && voice.error && ` · ${voice.error}`}
        {voice.permission === "denied" && " · Trình duyệt từ chối quyền dùng mic — hãy dùng ô nhập văn bản."}
        {voice.permission === "unavailable" && " · Thiết bị này không hỗ trợ mic — hãy dùng ô nhập văn bản."}
      </p>
    </div>
  );
}
