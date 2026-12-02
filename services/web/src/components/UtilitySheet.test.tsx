// @vitest-environment jsdom
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import UtilitySheet from "./UtilitySheet";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("focuses the close control without scrolling and closes on Escape", async () => {
  const focus = vi.spyOn(HTMLElement.prototype, "focus");
  function Example() {
    const [open, setOpen] = useState(false);
    return <><button onClick={() => setOpen(true)}>Mở</button><UtilitySheet open={open} onClose={() => setOpen(false)}><button>Chia hóa đơn</button></UtilitySheet></>;
  }
  const user = userEvent.setup();
  render(<Example />);
  await user.click(screen.getByRole("button", { name: "Mở" }));
  expect(screen.getByRole("dialog").getAttribute("aria-hidden")).toBe("false");
  expect(document.activeElement).toBe(within(screen.getByRole("dialog")).getByRole("button", { name: "Đóng tiện ích" }));
  expect(focus).toHaveBeenCalledWith({ preventScroll: true });
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
});
