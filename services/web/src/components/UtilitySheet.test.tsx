// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import UtilitySheet from "./UtilitySheet";

afterEach(() => cleanup());

it("keeps conversation history and tools in one accessible utility", async () => {
  const user = userEvent.setup();
  const onClose = vi.fn();
  const onNewConversation = vi.fn();
  const onOpenConversation = vi.fn();
  render(
    <UtilitySheet open conversations={[{ id: "chat-1", title: "Mua điện thoại" }]}
      activeId="chat-1" onClose={onClose} onNewConversation={onNewConversation}
      onOpenConversation={onOpenConversation}>
      <button type="button">Đối soát giao dịch</button>
    </UtilitySheet>,
  );

  expect(screen.getByRole("dialog", { name: "Tiện ích" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Đối soát giao dịch" })).toBeTruthy();
  const savedChat = screen.getByRole("button", { name: "Mua điện thoại" });
  expect(savedChat.getAttribute("aria-current")).toBe("page");
  await user.click(savedChat);
  expect(onOpenConversation).toHaveBeenCalledWith("chat-1");
  await user.click(screen.getByRole("button", { name: "+ Phiên mới" }));
  expect(onNewConversation).toHaveBeenCalledOnce();
  await user.keyboard("{Escape}");
  expect(onClose).toHaveBeenCalledOnce();
});
