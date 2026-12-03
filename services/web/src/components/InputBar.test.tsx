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

it("attaches an image from the plus control and sends it with the question", async () => {
  const user = userEvent.setup();
  const onSubmitImage = vi.fn().mockResolvedValue(true);
  render(<InputBar voice={makeVoice()} busy={false} disabled={false} onSubmitText={vi.fn()}
    onSubmitImage={onSubmitImage} onStartVoice={vi.fn()} onStopVoice={vi.fn()}
    voiceFallbackNotice={null} utilityOpen={false} onToggleUtility={vi.fn()} />);
  expect(screen.getByRole("button", { name: "Thêm ảnh" })).toBeTruthy();
  const image = new File(["image"], "hoadon.png", { type: "image/png" });
  await user.upload(screen.getByLabelText("Chọn ảnh cho cuộc trò chuyện"), image);
  expect(screen.getByText("hoadon.png")).toBeTruthy();
  await user.type(screen.getByRole("textbox"), "Tổng là bao nhiêu?");
  await user.click(screen.getByRole("button", { name: "Gửi" }));
  expect(onSubmitImage).toHaveBeenCalledWith("Tổng là bao nhiêu?", image);
  expect(screen.queryByText("hoadon.png")).toBeNull();
});

it("keeps the selected image after a failed send and allows removing it", async () => {
  const user = userEvent.setup();
  const onSubmitImage = vi.fn().mockResolvedValue(false);
  render(<InputBar voice={makeVoice()} busy={false} disabled={false} onSubmitText={vi.fn()}
    onSubmitImage={onSubmitImage} onStartVoice={vi.fn()} onStopVoice={vi.fn()}
    voiceFallbackNotice={null} utilityOpen={false} onToggleUtility={vi.fn()} />);
  await user.upload(screen.getByLabelText("Chọn ảnh cho cuộc trò chuyện"), new File(["image"], "anh.png", { type: "image/png" }));
  await user.click(screen.getByRole("button", { name: "Gửi" }));
  expect(onSubmitImage).toHaveBeenCalledWith("", expect.any(File));
  expect(screen.getByText("anh.png")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Bỏ ảnh đã chọn" }));
  expect(screen.queryByText("anh.png")).toBeNull();
});

it("rejects images over five megabytes before upload", async () => {
  const user = userEvent.setup();
  const onSubmitImage = vi.fn();
  render(<InputBar voice={makeVoice()} busy={false} disabled={false} onSubmitText={vi.fn()}
    onSubmitImage={onSubmitImage} onStartVoice={vi.fn()} onStopVoice={vi.fn()}
    voiceFallbackNotice={null} utilityOpen={false} onToggleUtility={vi.fn()} />);
  const image = new File([new Uint8Array(5 * 1024 * 1024 + 1)], "big.png", { type: "image/png" });
  await user.upload(screen.getByLabelText("Chọn ảnh cho cuộc trò chuyện"), image);
  expect(screen.getByRole("alert").textContent).toContain("5 MB");
  expect(onSubmitImage).not.toHaveBeenCalled();
});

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
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.getByText("Đang nghe bạn")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Gửi ngay" }));
  await user.click(screen.getByRole("button", { name: "Kết thúc cuộc gọi" }));
  expect(onSendCallUtterance).toHaveBeenCalledOnce();
  expect(onToggleCall).toHaveBeenCalledOnce();
});

function renderCallBar(overrides: { busy?: boolean; voiceState?: MicDemoController["voiceState"] } = {}) {
  const onToggleCall = vi.fn();
  render(<InputBar voice={{ ...makeVoice(), voiceState: overrides.voiceState ?? "idle" }} busy={overrides.busy ?? false}
    disabled={false} onSubmitText={vi.fn()} onStartVoice={vi.fn()} onStopVoice={vi.fn()} voiceFallbackNotice={null}
    utilityOpen={false} onToggleUtility={vi.fn()} callAvailable onToggleCall={onToggleCall} />);
  return onToggleCall;
}

it("offers the live call button only when calls are available, and starts the call from it", async () => {
  const user = userEvent.setup();
  const onToggleCall = renderCallBar();
  const call = screen.getByRole("button", { name: "Gọi trực tiếp" });
  expect(call.getAttribute("title")).toBe("Gọi trực tiếp");
  expect((call as HTMLButtonElement).disabled).toBe(false);
  await user.click(call);
  expect(onToggleCall).toHaveBeenCalledOnce();
});

it("does not start a call while an answer is pending or the mic is already listening", () => {
  renderCallBar({ busy: true });
  expect((screen.getByRole("button", { name: "Gọi trực tiếp" }) as HTMLButtonElement).disabled).toBe(true);
  cleanup();
  renderCallBar({ voiceState: "listening" });
  expect((screen.getByRole("button", { name: "Gọi trực tiếp" }) as HTMLButtonElement).disabled).toBe(true);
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
