import { useEffect, useId, useRef, useState } from "react";
import type { MicDemoController } from "../voice/useMicDemo";
import VoiceCallPanel from "./VoiceCallPanel";

interface InputBarProps {
  voice: MicDemoController;
  busy: boolean;
  disabled: boolean;
  onSubmitText: (text: string) => void;
  onSubmitImage?: (text: string, image: File) => Promise<boolean>;
  /** Starts click-to-talk; resolves true when fallback sent the typed text. */
  onStartVoice: (text: string) => Promise<boolean>;
  /** Stops capture and commits one transcript turn. */
  onStopVoice: () => Promise<void>;
  onStopSpeech?: () => void;
  callAvailable?: boolean;
  callActive?: boolean;
  callConnecting?: boolean;
  callMuted?: boolean;
  callAutomatic?: boolean;
  onToggleCallMic?: () => void;
  onToggleCall?: () => void;
  onSendCallUtterance?: () => void;
  /** Honest "voice fell back to text" status line; null when there is nothing to report. */
  voiceFallbackNotice: string | null;
  utilityOpen: boolean;
  onToggleUtility: () => void;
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
 * upward for longer questions. The utility launcher is separate from voice.
 * Mic, utility and send
 * controls meet the >=44x44px tap target floor (F02.4).
 */
export default function InputBar({
  voice,
  busy,
  disabled,
  onSubmitText,
  onSubmitImage,
  onStartVoice,
  onStopVoice,
  onStopSpeech,
  callAvailable,
  callActive,
  callConnecting = false,
  callMuted = false,
  callAutomatic = true,
  onToggleCallMic,
  onToggleCall,
  onSendCallUtterance,
  voiceFallbackNotice,
  utilityOpen,
  onToggleUtility,
}: InputBarProps) {
  const [text, setText] = useState("");
  const [image, setImage] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [imageError, setImageError] = useState("");
  const [sendingImage, setSendingImage] = useState(false);
  const imageInput = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    if (!image || typeof URL.createObjectURL !== "function") { setPreview(null); return; }
    const url = URL.createObjectURL(image);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [image]);
  const inputId = useId();
  const statusId = useId();
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const barRef = useRef<HTMLDivElement | null>(null);
  const callButtonRef = useRef<HTMLButtonElement | null>(null);
  const wasCalling = useRef(false);
  useEffect(() => {
    if (!callActive && wasCalling.current) callButtonRef.current?.focus({ preventScroll: true });
    wasCalling.current = !!callActive;
  }, [callActive]);

  useEffect(() => {
    const bar = barRef.current;
    const app = bar?.closest<HTMLElement>(".app");
    if (!bar || !app) return;
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      app.style.setProperty("--input-bar-height", `${bar.offsetHeight}px`);
    });
    observer.observe(bar);
    return () => {
      observer.disconnect();
      app.style.removeProperty("--input-bar-height");
    };
  }, []);

  useEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    // Let the browser calculate the natural height again after every edit,
    // then cap it so a long question never hides the transcript completely.
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(textarea.scrollHeight, 128)}px`;
  }, [text]);

  function submit() {
    if (disabled || sendingImage) return;
    if (image && onSubmitImage) {
      setSendingImage(true);
      setImageError("");
      void onSubmitImage(text, image).then((accepted) => {
        if (accepted) { setImage(null); setText(""); }
      }).catch(() => setImageError("Chưa gửi được ảnh. Bạn thử lại nhé.")).finally(() => setSendingImage(false));
      return;
    }
    if (!text.trim()) return;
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
    <div ref={barRef} className="input-bar">
      {callActive ? <VoiceCallPanel state={voice.voiceState} connecting={callConnecting} muted={callMuted} automatic={callAutomatic}
        busy={busy} notice={voiceFallbackNotice} onEnd={onToggleCall} onToggleMic={onToggleCallMic}
        onSend={onSendCallUtterance} onStopSpeech={onStopSpeech} /> : <>
      {image && <div className="chat-image-preview">
        {preview && <img src={preview} alt="Ảnh đã chọn để hỏi trợ lý" />}
        <span>{image.name}</span>
        <button type="button" aria-label="Bỏ ảnh đã chọn" disabled={sendingImage} onClick={() => setImage(null)}>×</button>
      </div>}
      {imageError && <p role="alert">{imageError}</p>}
      {sendingImage && <p role="status">Đang đọc ảnh và trả lời…</p>}
      <div className="input-bar-row">
        {onSubmitImage && <>
          <input ref={imageInput} type="file" className="visually-hidden" aria-label="Chọn ảnh cho cuộc trò chuyện"
            accept="image/jpeg,image/png,image/gif,image/webp,image/heic,image/heif,image/avif,image/bmp,image/tiff,.heic,.heif,.avif,.bmp,.tif,.tiff"
            disabled={disabled || busy || sendingImage} onChange={(event) => {
              const selected = event.target.files?.[0];
              event.target.value = "";
              if (!selected) return;
              if (selected.size === 0 || selected.size > 5 * 1024 * 1024) {
                setImageError("Chọn ảnh có dung lượng từ 1 byte đến 5 MB."); return;
              }
              setImageError(""); setImage(selected);
            }} />
          <button type="button" className="icon-button" aria-label="Thêm ảnh" title="Thêm ảnh"
            disabled={disabled || busy || sendingImage} onClick={() => imageInput.current?.click()}>
            <span aria-hidden="true" style={{ fontSize: 28 }}>+</span>
          </button>
        </>}
        <button
          type="button"
          id="utility-toggle"
          className="icon-button utility-button"
          aria-label="Mở tiện ích"
          aria-expanded={utilityOpen}
          aria-controls="chat-utility-sheet"
          onClick={onToggleUtility}
        >
          <MenuIcon />
        </button>
        <div className={"composer-field" + (text.length > 0 ? " composer-field--editing" : "")}>
          <label htmlFor={inputId} className="visually-hidden">
            Nhập câu hỏi cho trợ lý
          </label>
          <textarea
            ref={textareaRef}
            id={inputId}
            placeholder={disabled ? "Đang kết nối…" : "Nhắn tin…"}
            value={text}
            disabled={disabled || sendingImage}
            maxLength={2000}
            rows={1}
            inputMode="text"
            enterKeyHint="send"
            autoComplete="off"
            autoCapitalize="sentences"
            spellCheck
            onFocus={() => {
              requestNativeKeyboard();
            }}
            onClick={requestNativeKeyboard}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                submit();
              }
            }}
            aria-describedby={statusId}
          />
          {(text.trim() || image) && <button
            type="button"
            className="send-button"
            disabled={disabled || sendingImage || (!text.trim() && !image)}
            aria-busy={busy}
            aria-label={busy ? "Ngắt và gửi" : "Gửi"}
            onClick={submit}
          >
            {busy ? <StopIcon /> : <ArrowUpIcon />}
          </button>}
        {!image &&
        <button
          type="button"
          className={"voice-button voice-button--" + voice.voiceState}
          aria-label={micLabel}
          title={micLabel}
          disabled={disabled || !!image || sendingImage ||
            voice.voiceState === "processing" || (voice.voiceState === "speaking" && !onStopSpeech) || busy}
          onClick={handleMicPress}
        >
          {(voice.voiceState === "speaking" || voice.voiceState === "listening") && (
            <span>Dừng</span>
          )}
          {voice.voiceState === "speaking" || voice.voiceState === "listening" ? <StopIcon /> : <MicIcon />}
        </button>}
        </div>
        {callAvailable && (
          <button
            ref={callButtonRef}
            type="button"
            className="icon-button"
            aria-label="Gọi trực tiếp"
            title="Gọi trực tiếp"
            disabled={disabled || !!image || sendingImage || busy || voice.voiceState === "listening"}
            onClick={onToggleCall}
          >
            <PhoneIcon />
          </button>
        )}
      </div>
      <div className="voice-feedback">
      <p id={statusId} className={"voice-status" + (voice.voiceState === "idle" && voice.permission !== "denied" && voice.permission !== "unavailable" && !voiceFallbackNotice && !callActive ? " voice-status--quiet" : "")} role="status">
        {voice.voiceState === "idle" && (voiceFallbackNotice || voice.permission === "denied" || voice.permission === "unavailable")
          ? "Giọng nói chưa sẵn sàng" : STATE_LABEL[voice.voiceState]}
        {voice.permission === "denied" && !voiceFallbackNotice && " · Trình duyệt từ chối quyền dùng mic — hãy nhập câu hỏi bằng văn bản."}
        {voice.permission === "unavailable" && !voiceFallbackNotice && " · Thiết bị này không hỗ trợ mic — hãy nhập câu hỏi bằng văn bản."}
        {voiceFallbackNotice && ` · ${voiceFallbackNotice}`}
      </p>
      </div>
      </>}
    </div>
  );
}

function MenuIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d="M4 6.5h16M4 12h16M4 17.5h16" />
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

function PhoneIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d="M4 6c0 7.7 6.3 14 14 14h1l2-4-5-2-1.5 2.2a12 12 0 0 1-6.7-6.7L10 8 8 3 4 5v1Z"
        fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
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
