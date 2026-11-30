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
    voiceLevel: 0,
    setMicrophoneStream: vi.fn(),
    setPermission: vi.fn(),
    setListening: vi.fn(),
    setProcessing: vi.fn(),
    setSpeaking: vi.fn(),
  };
}

function renderComposer() {
  const onSubmitText = vi.fn();
  render(
    <InputBar
      voice={makeVoice()}
      busy={false}
      disabled={false}
      onSubmitText={onSubmitText}
      onStartVoice={vi.fn().mockResolvedValue(false)}
      onStopVoice={vi.fn()}
      voiceFallbackNotice={null}
    />,
  );
  return { onSubmitText };
}

it("keeps recording and output semantics clear and offers deterministic insert prompts", async () => {
  const user = userEvent.setup();
  renderComposer();

  expect(screen.getByRole("button", { name: "Bắt đầu nói" }).getAttribute("title")).toBe("Bắt đầu nói");
  expect(screen.queryByRole("button", { name: /tắt tiếng|bật tiếng/i })).toBeNull();

  await user.click(screen.getByRole("button", { name: "Mở menu chèn" }));
  expect(screen.getByRole("menu", { name: "Nội dung có thể chèn" })).toBeTruthy();
  await user.click(screen.getByRole("menuitem", { name: /Gợi ý mức chi an toàn/ }));

  expect((screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" }) as HTMLTextAreaElement).value).toBe(
    "Mức chi an toàn tháng này là bao nhiêu?",
  );
});

it("uses a growing textarea and submits Enter while keeping Shift+Enter for a new line", async () => {
  const user = userEvent.setup();
  const { onSubmitText } = renderComposer();
  const input = screen.getByRole("textbox", { name: "Nhập câu hỏi cho trợ lý" });

  await user.type(input, "Dòng một");
  expect(input.closest(".input-bar")?.classList.contains("input-bar--expanded")).toBe(true);
  await user.keyboard("{Shift>}{Enter}{/Shift}Dòng hai");
  expect((input as HTMLTextAreaElement).value).toContain("\n");
  expect(onSubmitText).not.toHaveBeenCalled();

  await user.keyboard("{Enter}");
  expect(onSubmitText).toHaveBeenCalledWith("Dòng một\nDòng hai");
  expect((input as HTMLTextAreaElement).value).toBe("");
});
