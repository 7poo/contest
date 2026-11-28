import { useId, useState } from "react";
import type { MicDemoController } from "../voice/useMicDemo";

interface InputBarProps {
  voice: MicDemoController;
  busy: boolean;
  disabled: boolean;
  onSubmitText: (text: string) => void;
}

const STATE_LABEL: Record<string, string> = {
  idle: "Sẵn sàng",
  listening: "Đang nghe…",
  processing: "Đang xử lý…",
  speaking: "Đang trả lời…",
};

/**
 * Fixed text/mic input bar (F02.3). Mic recognition itself is not wired yet
 * (F07); the "Dữ liệu demo" label makes that explicit so it isn't mistaken
 * for a finished voice pipeline. Mic and send buttons meet the >=44x44px tap
 * target floor (F02.4).
 */
export default function InputBar({ voice, busy, disabled, onSubmitText }: InputBarProps) {
  const [text, setText] = useState("");
  const inputId = useId();
  const statusId = useId();

  function submit() {
    if (!text.trim() || disabled || busy) return;
    onSubmitText(text);
    setText("");
  }

  const micLabel =
    voice.voiceState === "listening"
      ? "Dừng nghe"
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
          onClick={() => void voice.tapMic()}
        >
          🎙️
        </button>
        <button type="button" disabled={disabled || busy || !text.trim()} aria-busy={busy} onClick={submit}>
          Gửi
        </button>
      </div>
      <p id={statusId} className="voice-status" role="status">
        {STATE_LABEL[voice.voiceState]}
        {voice.permission === "denied" && " · Trình duyệt từ chối quyền dùng mic — hãy dùng ô nhập văn bản."}
        {voice.permission === "unavailable" && " · Thiết bị này không hỗ trợ mic — hãy dùng ô nhập văn bản."}
      </p>
    </div>
  );
}
