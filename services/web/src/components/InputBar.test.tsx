// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import InputBar from "./InputBar";
import type { MicDemoController } from "../voice/useMicDemo";

afterEach(() => cleanup());

function makeVoice(): MicDemoController {
  return {
    voiceState: "idle",
    permission: "unknown",
    setPermission: vi.fn(),
    setListening: vi.fn(),
    setProcessing: vi.fn(),
    setSpeaking: vi.fn(),
  };
}

function renderComposer() {
  const onSubmitText = vi.fn();
  const onToggleUtility = vi.fn();
  render(
    <InputBar
      voice={makeVoice()}
      busy={false}
      disabled={false}
      onSubmitText={onSubmitText}
      onStartVoice={vi.fn().mockResolvedValue(false)}
      onStopVoice={vi.fn()}
      voiceFallbackNotice={null}
      utilityOpen={false}
      onToggleUtility={onToggleUtility}
    />,
  );
  return { onSubmitText, onToggleUtility };
}

it("keeps voice separate and opens the utility from its grid button", async () => {
  const user = userEvent.setup();
  const { onToggleUtility } = renderComposer();

  expect(screen.getByRole("button", { name: "Bắt đầu nói" }).getAttribute("title")).toBe("Bắt đầu nói");
  expect(screen.queryByRole("button", { name: "Gọi trực tiếp" })).toBeNull();
  expect(screen.queryByRole("button", { name: /tắt tiếng|bật tiếng/i })).toBeNull();

  const utility = screen.getByRole("button", { name: "Mở tiện ích" });
  expect(utility.getAttribute("aria-expanded")).toBe("false");
  await user.click(utility);
  expect(onToggleUtility).toHaveBeenCalledOnce();
  expect(screen.getByRole("button", { name: "Bắt đầu nói" })).toBeTruthy();
});

it("hides the idle ready label after microphone permission is granted but shows permission errors", () => {
  const props = { busy: false, disabled: false, onSubmitText: vi.fn(), onStartVoice: vi.fn(), onStopVoice: vi.fn(), voiceFallbackNotice: null, utilityOpen: false, onToggleUtility: vi.fn() };
  const { rerender } = render(<InputBar {...props} voice={{ ...makeVoice(), permission: "granted" }} />);
  expect(screen.getByRole("status").classList.contains("voice-status--quiet")).toBe(true);
  rerender(<InputBar {...props} voice={{ ...makeVoice(), permission: "denied" }} />);
  expect(screen.getByRole("status").classList.contains("voice-status--quiet")).toBe(false);
  expect(screen.getByRole("status").textContent).toContain("từ chối quyền dùng mic");
});

it("labels the active call clearly and keeps ending and sending the call available", async () => {
  const onToggleCall = vi.fn();
  const onSendCallUtterance = vi.fn();
  const user = userEvent.setup();
  render(<InputBar voice={{ ...makeVoice(), voiceState: "listening" }} busy={false} disabled={false}
    onSubmitText={vi.fn()} onStartVoice={vi.fn()} onStopVoice={vi.fn()} voiceFallbackNotice={null}
    utilityOpen={false} onToggleUtility={vi.fn()} callActive
    onToggleCall={onToggleCall} onSendCallUtterance={onSendCallUtterance} />);
  expect((screen.getByRole("button", { name: "Mic đang dùng trong cuộc gọi" }) as HTMLButtonElement).disabled).toBe(true);
  await user.click(screen.getByRole("button", { name: "Gửi câu vừa nói" }));
  await user.click(screen.getByRole("button", { name: "Kết thúc cuộc gọi" }));
  expect(onSendCallUtterance).toHaveBeenCalledOnce();
  expect(onToggleCall).toHaveBeenCalledOnce();
});

it("uses a growing textarea and submits Enter while keeping Shift+Enter for a new line", async () => {
  const user = userEvent.setup();
  const { onSubmitText } = renderComposer();
  const input = screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" });

  await user.type(input, "Dòng một");
  expect(input.closest(".composer-field")?.classList.contains("composer-field--editing")).toBe(true);
  expect((input as HTMLTextAreaElement).value).toBe("Dòng một");
  await user.keyboard("{Shift>}{Enter}{/Shift}Dòng hai");
  expect((input as HTMLTextAreaElement).value).toContain("\n");
  expect(onSubmitText).not.toHaveBeenCalled();

  await user.keyboard("{Enter}");
  expect(onSubmitText).toHaveBeenCalledWith("Dòng một\nDòng hai");
  expect((input as HTMLTextAreaElement).value).toBe("");
  expect(input.closest(".composer-field")?.classList.contains("composer-field--editing")).toBe(false);
});
