// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { VoiceInputController } from "../voice/types";
import InputBar from "./InputBar";

function voice(overrides: Partial<VoiceInputController> = {}): VoiceInputController {
  return {
    voiceState: "idle",
    permission: "granted",
    muted: false,
    toggleMute: vi.fn(),
    tapMic: vi.fn(async () => undefined),
    setProcessing: vi.fn(),
    setSpeaking: vi.fn(),
    lastTranscript: null,
    error: null,
    elapsedMs: 0,
    listen: vi.fn(async () => undefined),
    ...overrides,
  };
}

function bar(v: VoiceInputController) {
  const props = { onSubmitText: vi.fn(), onInterrupt: vi.fn() };
  render(<InputBar voice={v} busy={false} disabled={false} {...props} />);
  return props;
}

afterEach(cleanup);

describe("InputBar", () => {
  it("sends typed text as a turn on Enter and clears the field", async () => {
    const props = bar(voice());
    const input = screen.getByLabelText("Nhập câu hỏi cho trợ lý") as HTMLInputElement;
    await userEvent.type(input, "mua điện thoại 25 triệu{Enter}");
    expect(props.onSubmitText).toHaveBeenCalledWith("mua điện thoại 25 triệu");
    expect(input.value).toBe("");
  });

  it("tapping the mic while the assistant speaks cuts it off first (barge-in)", async () => {
    const v = voice({ voiceState: "speaking" });
    const props = bar(v);
    await userEvent.click(screen.getByRole("button", { name: "Ngắt lời và nói" }));
    expect(props.onInterrupt).toHaveBeenCalledTimes(1);
    expect(v.tapMic).toHaveBeenCalledTimes(1);
  });

  it("tapping the mic when idle just starts listening", async () => {
    const v = voice();
    const props = bar(v);
    await userEvent.click(screen.getByRole("button", { name: "Bắt đầu nói" }));
    expect(v.tapMic).toHaveBeenCalledTimes(1);
    expect(props.onInterrupt).not.toHaveBeenCalled();
  });

  it("says the turn ends by itself while listening", () => {
    bar(voice({ voiceState: "listening", elapsedMs: 2400 }));
    expect(screen.getByRole("status").textContent).toContain("tự gửi khi bạn ngừng nói");
  });

  it("points to typing when the mic is denied", () => {
    bar(voice({ permission: "denied" }));
    expect(screen.getByRole("status").textContent).toContain("hãy dùng ô nhập văn bản");
  });

  it("a muted mic cannot be started", () => {
    bar(voice({ muted: true }));
    expect((screen.getByRole("button", { name: "Mic đang tắt tiếng" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
