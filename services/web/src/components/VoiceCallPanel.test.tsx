// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import VoiceCallPanel from "./VoiceCallPanel";

afterEach(cleanup);
const defaults = { state: "listening" as const, connecting: false, muted: false, busy: false, notice: null };

it("shows opening instead of listening before capture is ready, and always allows ending", async () => {
  const end = vi.fn();
  const user = userEvent.setup();
  render(<VoiceCallPanel {...defaults} connecting onEnd={end} />);
  expect(screen.getByText("Đang mở mic")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Tắt mic" }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole("button", { name: "Gửi ngay" }) as HTMLButtonElement).disabled).toBe(true);
  const button = screen.getByRole("button", { name: "Kết thúc cuộc gọi" });
  expect(document.activeElement).toBe(button);
  await user.click(button);
  expect(end).toHaveBeenCalledOnce();
});

it("distinguishes mic off, processing and actual audio playback", async () => {
  const toggle = vi.fn();
  const stop = vi.fn();
  const user = userEvent.setup();
  const { rerender } = render(<VoiceCallPanel {...defaults} muted onToggleMic={toggle} />);
  expect(screen.getByText("Mic đang tắt")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Bật mic" }).getAttribute("aria-pressed")).toBe("true");
  await user.click(screen.getByRole("button", { name: "Bật mic" }));
  expect(toggle).toHaveBeenCalledOnce();
  rerender(<VoiceCallPanel {...defaults} busy state="processing" />);
  expect(screen.getByText("Đang xử lý")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Gửi ngay" }) as HTMLButtonElement).disabled).toBe(true);
  rerender(<VoiceCallPanel {...defaults} busy state="speaking" onStopSpeech={stop} />);
  expect(screen.getByText("FinTwin đang trả lời")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Dừng đọc" }));
  expect(stop).toHaveBeenCalledOnce();
});

it("shows capture problems beside controls and sends only an explicit send action", async () => {
  const send = vi.fn();
  const user = userEvent.setup();
  render(<VoiceCallPanel {...defaults} notice="Chưa thấy tín hiệu từ mic." onSend={send} />);
  expect(screen.getByText("Chưa thấy tín hiệu từ mic.")).toBeTruthy();
  expect(screen.getByText(/Tự kết thúc sau 5 phút/)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Gửi ngay" }));
  expect(send).toHaveBeenCalledOnce();
});

it("does not promise automatic sending when the speech detector is unavailable", () => {
  const { rerender } = render(<VoiceCallPanel {...defaults} automatic={false} />);
  expect(screen.getByText("Nói xong bấm Gửi ngay. Tự gửi đang tạm tắt.")).toBeTruthy();
  expect(screen.queryByText(/Ngừng một nhịp để gửi/)).toBeNull();
  rerender(<VoiceCallPanel {...defaults} state="speaking" automatic={false} />);
  expect(screen.queryByText(/Bạn có thể nói để ngắt/)).toBeNull();
  expect(screen.getByText("Bấm Dừng đọc để ngắt câu trả lời.")).toBeTruthy();
});
