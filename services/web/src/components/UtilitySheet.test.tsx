// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import UtilitySheet from "./UtilitySheet";

afterEach(() => cleanup());

it("keeps conversation history in an accessible utility", async () => {
  const user = userEvent.setup();
  const onClose = vi.fn();
  const onNewConversation = vi.fn();
  const onOpenConversation = vi.fn();
  render(
    <UtilitySheet open conversations={[{ id: "chat-1", title: "Mua điện thoại" }]}
      activeId="chat-1" onClose={onClose} onNewConversation={onNewConversation}
      onOpenConversation={onOpenConversation} onDeleteConversation={vi.fn().mockResolvedValue(true)} busy={false} />,
  );

  expect(screen.getByRole("dialog", { name: "Lịch sử hoạt động" })).toBeTruthy();
  expect(screen.queryByText("Công cụ tài chính")).toBeNull();
  const savedChat = screen.getByRole("button", { name: "Mua điện thoại" });
  expect(savedChat.getAttribute("aria-current")).toBe("page");
  await user.click(savedChat);
  expect(onOpenConversation).toHaveBeenCalledWith("chat-1");
  await user.click(screen.getByRole("button", { name: /Trò chuyện mới/ }));
  expect(onNewConversation).toHaveBeenCalledOnce();
  await user.keyboard("{Escape}");
  expect(onClose).toHaveBeenCalledOnce();
});

it("deletes the selected conversation immediately when its button is clicked", async () => {
  const user = userEvent.setup();
  const onDelete = vi.fn().mockResolvedValue(true);
  render(
    <UtilitySheet open conversations={[{ id: "chat-1", title: "Mua điện thoại" }]}
      activeId="chat-1" onClose={vi.fn()} onNewConversation={vi.fn()} onOpenConversation={vi.fn()}
      onDeleteConversation={onDelete} busy={false} />,
  );
  await user.click(screen.getByRole("button", { name: "Xóa cuộc trò chuyện: Mua điện thoại" }));
  expect(onDelete).toHaveBeenCalledOnce();
  expect(onDelete).toHaveBeenCalledWith("chat-1");
  expect(screen.queryByRole("button", { name: "Xác nhận xóa" })).toBeNull();
});
