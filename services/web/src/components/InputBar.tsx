import { useEffect, useId, useRef, useState } from "react";
import type { MicDemoController } from "../voice/useMicDemo";

interface InputBarProps {
  voice: MicDemoController;
  busy: boolean;
  disabled: boolean;
  onSubmitText: (text: string) => void;
  /** Starts click-to-talk; resolves true when fallback sent the typed text. */
  onStartVoice: (text: string) => Promise<boolean>;
  /** Stops capture and commits one transcript turn. */
  onStopVoice: () => Promise<void>;
  onStopSpeech?: () => void;
  callAvailable?: boolean;
  callActive?: boolean;
  onToggleCall?: () => void;
  onSendCallUtterance?: () => void;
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
 * Text/mic composer. When realtime voice is unavailable, a typed question
 * still uses the regular text gateway and the status line says so. The composer uses a native
 * textarea so mobile browsers open their own keyboard and the field grows
 * upward for longer questions. The insert menu only adds deterministic demo
 * prompts; it does not imply CSV/file ingestion. Mic, insert and send
 * controls meet the >=44x44px tap target floor (F02.4).
 */
export default function InputBar({
  voice,
  busy,
  disabled,
  onSubmitText,
  onStartVoice,
  onStopVoice,
  onStopSpeech,
  callAvailable,
  callActive,
  onToggleCall,
  onSendCallUtterance,
  voiceFallbackNotice,
}: InputBarProps) {
  const [text, setText] = useState("");
  const [focused, setFocused] = useState(false);
  const [insertOpen, setInsertOpen] = useState(false);
  const inputId = useId();
  const statusId = useId();
  const insertMenuId = useId();
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    // Let the browser calculate the natural height again after every edit,
    // then cap it so a long question never hides the transcript completely.
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(textarea.scrollHeight, 128)}px`;
  }, [text]);

  function submit() {
    if (!text.trim() || disabled) return;
    onSubmitText(text);
    setText("");
  }

  function handleMicPress() {
    if (voice.voiceState === "speaking") {
      onStopSpeech?.();
      return;
    }
    if (voice.voiceState === "listening") {
      void onStopVoice();
      return;
    }
    const typed = text;
    void onStartVoice(typed).then((consumedTypedText) => {
      if (consumedTypedText) setText((current) => (current === typed ? "" : current));
    });
  }

  function insertPrompt(prompt: string) {
    setText(prompt);
    setInsertOpen(false);
    window.setTimeout(() => textareaRef.current?.focus(), 0);
  }

  function requestNativeKeyboard() {
    // Android Chrome exposes the Virtual Keyboard API. On iOS and other
    // browsers, focusing the editable textarea is the correct native path;
    // this optional call simply makes the intent explicit where supported.
    const virtualKeyboard = (
      navigator as Navigator & {
        virtualKeyboard?: { overlaysContent?: boolean; show?: () => void };
      }
    ).virtualKeyboard;
    if (virtualKeyboard) {
      try {
        virtualKeyboard.overlaysContent = false;
        virtualKeyboard.show?.();
      } catch {
        // Some browsers expose the property but reject show() outside a
        // trusted gesture; the focused textarea still opens their keyboard.
      }
    }
  }

  const micLabel = voice.voiceState === "speaking" ? "Dừng phát" :
    voice.voiceState === "listening" ? "Dừng nghe và gửi" : "Bắt đầu nói";

  return (
    <div className={"input-bar" + (focused || text ? " input-bar--expanded" : "")}>
      <div className="input-bar-row">
        <button
          type="button"
          className="icon-button insert-button"
          aria-label="Mở menu chèn"
          aria-expanded={insertOpen}
          aria-controls={insertMenuId}
          onClick={() => setInsertOpen((open) => !open)}
        >
          <PlusIcon />
        </button>
        <div className="composer-field">
          <SparkleIcon />
          <label htmlFor={inputId} className="visually-hidden">
            Nhập câu hỏi cho trợ lý
          </label>
          <textarea
            ref={textareaRef}
            id={inputId}
            placeholder={disabled ? "Đang kết nối…" : "Hỏi FinTwin…"}
            value={text}
            disabled={disabled}
            maxLength={2000}
            rows={1}
            inputMode="text"
            enterKeyHint="send"
            autoComplete="off"
            autoCapitalize="sentences"
            spellCheck
            onFocus={() => {
              setFocused(true);
              requestNativeKeyboard();
            }}
            onClick={requestNativeKeyboard}
            onBlur={() => setFocused(false)}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                submit();
              }
            }}
            aria-describedby={statusId}
          />
          <button
            type="button"
            className="send-button"
            disabled={disabled || !text.trim()}
            aria-busy={busy}
            aria-label={busy ? "Ngắt và gửi" : "Gửi"}
            onClick={submit}
          >
            {busy ? <StopIcon /> : <ArrowUpIcon />}
          </button>
        </div>
        <button
          type="button"
          className={"voice-button voice-button--" + voice.voiceState}
          aria-label={micLabel}
          title={micLabel}
          disabled={disabled || (callActive && voice.voiceState !== "speaking") ||
            voice.voiceState === "processing" || (voice.voiceState === "speaking" && !onStopSpeech) || busy}
          onClick={handleMicPress}
        >
          <span>{voice.voiceState === "speaking" ? "Dừng" : "Nói"}</span>
          {voice.voiceState === "speaking" ? <StopIcon /> : <MicIcon />}
        </button>
        {callAvailable && (
          <button
            type="button"
            className="icon-button"
            aria-label={callActive ? "Kết thúc cuộc gọi" : "Gọi trực tiếp"}
            title={callActive ? "Kết thúc cuộc gọi" : "Gọi trực tiếp"}
            disabled={disabled || (!callActive && (busy || voice.voiceState === "listening"))}
            onClick={onToggleCall}
          >
            {callActive ? <StopIcon /> : <PhoneIcon />}
          </button>
        )}
      </div>
      {insertOpen && (
        <div id={insertMenuId} className="insert-menu" role="menu" aria-label="Nội dung có thể chèn">
          <p>Chèn nhanh vào câu hỏi</p>
          <button type="button" role="menuitem" onClick={() => insertPrompt("Mức chi an toàn tháng này là bao nhiêu?")}>
            <span aria-hidden="true">📅</span> Gợi ý mức chi an toàn
          </button>
          <button type="button" role="menuitem" onClick={() => insertPrompt("Mô phỏng một khoản chi lớn giúp mình.")}>
            <span aria-hidden="true">🧮</span> Mô phỏng một khoản chi
          </button>
        </div>
      )}
      <p id={statusId} className="voice-status" role="status">
        {callActive && voice.voiceState === "listening"
          ? "Cuộc gọi đang nghe. Bạn nói trước, rồi ngừng một nhịp để gửi."
          : STATE_LABEL[voice.voiceState]}
        {voice.permission === "denied" && !voiceFallbackNotice && " · Trình duyệt từ chối quyền dùng mic — hãy nhập câu hỏi bằng văn bản."}
        {voice.permission === "unavailable" && !voiceFallbackNotice && " · Thiết bị này không hỗ trợ mic — hãy nhập câu hỏi bằng văn bản."}
        {voiceFallbackNotice && ` · ${voiceFallbackNotice}`}
      </p>
      {callActive && voice.voiceState === "listening" && (
        <button
          type="button"
          className="call-send-button"
          disabled={disabled || busy}
          onClick={onSendCallUtterance}
        >
          Gửi câu vừa nói
        </button>
      )}
    </div>
  );
}

function PlusIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d="M12 5v14M5 12h14" />
    </svg>
  );
}

function SparkleIcon() {
  return (
    <svg className="composer-sparkle" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d="m12 2 1.8 6.2L20 10l-6.2 1.8L12 18l-1.8-6.2L4 10l6.2-1.8L12 2Z" />
      <path d="m19 16 .8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16Z" />
    </svg>
  );
}

function MicIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <rect x="8" y="3" width="8" height="12" rx="4" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6" />
    </svg>
  );
}

function ArrowUpIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d="m12 19V5M6 11l6-6 6 6" />
    </svg>
  );
}

function StopIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <rect x="7" y="7" width="10" height="10" rx="2" />
    </svg>
  );
}

function PhoneIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d="M4 6c0 7.7 6.3 14 14 14h1l2-4-5-2-1.5 2.2a12 12 0 0 1-6.7-6.7L10 8 8 3 4 5v1Z"
        fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
    </svg>
  );
}
