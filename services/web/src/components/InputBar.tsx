import { useId, useState } from "react";
import type { MicDemoController } from "../voice/useMicDemo";

interface InputBarProps {
  voice: MicDemoController;
  busy: boolean;
  disabled: boolean;
  onSubmitText: (text: string) => void;
  /**
   * Mic-button path (F07 wiring): called with whatever is currently typed
   * (may be empty) and the real mic-permission outcome from
   * `voice.tapMic()`. The caller (state/chat.ts's `askViaMic`) runs it
   * through `selectVoiceAdapter()` — today that always falls back to text,
   * honestly reported via `voiceFallbackNotice`.
   */
  onSubmitViaMic: (text: string, micPermission: Awaited<ReturnType<MicDemoController["tapMic"]>>) => void;
  /** Honest "voice fell back to text" status line; null when there is nothing to report. */
  voiceFallbackNotice: string | null;
}

const STATE_LABEL: Record<string, string> = {
  idle: "Sẵn sàng",
  listening: "Đang nghe…",
  processing: "Đang xử lý…",
  speaking: "Đang trả lời…",
};

/**
 * Fixed text/mic input bar (F02.3). There is still no speech-to-text in this
 * repo (F07.1/F07.2 remain open — see docs/release-plan-fe.md and
 * src/voice/providerAdapter.ts): pressing mic requests the real browser mic
 * permission, then always routes through `selectVoiceAdapter()`'s text
 * fallback (`onSubmitViaMic`), honestly reported via `voiceFallbackNotice`
 * rather than pretending voice was understood. The "Dữ liệu demo" label
 * keeps that explicit. Mic and send buttons meet the >=44x44px tap target
 * floor (F02.4).
 */
export default function InputBar({
  voice,
  busy,
  disabled,
  onSubmitText,
  onSubmitViaMic,
  voiceFallbackNotice,
}: InputBarProps) {
  const [text, setText] = useState("");
  const inputId = useId();
  const statusId = useId();

  function submit() {
    if (!text.trim() || disabled) return;
    onSubmitText(text);
    setText("");
  }

  function handleMicPress() {
    const typed = text;
    void voice.tapMic().then((micPermission) => onSubmitViaMic(typed, micPermission));
    if (typed.trim()) setText("");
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
          maxLength={2000}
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
          onClick={handleMicPress}
        >
          🎙️
        </button>
        <button type="button" disabled={disabled || !text.trim()} aria-busy={busy} onClick={submit}>
          {busy ? "Ngắt và gửi" : "Gửi"}
        </button>
      </div>
      <p id={statusId} className="voice-status" role="status">
        {STATE_LABEL[voice.voiceState]}
        {voice.permission === "denied" && !voiceFallbackNotice && " · Trình duyệt từ chối quyền dùng mic — hãy dùng ô nhập văn bản."}
        {voice.permission === "unavailable" && !voiceFallbackNotice && " · Thiết bị này không hỗ trợ mic — hãy dùng ô nhập văn bản."}
        {voiceFallbackNotice && ` · ${voiceFallbackNotice}`}
      </p>
    </div>
  );
}
