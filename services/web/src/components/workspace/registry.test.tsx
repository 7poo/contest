// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { ALLOWLISTED_UI_TYPES, isAllowlistedUiComponentType, renderUiComponentEvent } from "./registry";

afterEach(() => cleanup());

describe("F04.1 closed component registry", () => {
  it("is exactly the 5-type allowlist events.py/api-contract.md define", () => {
    expect(ALLOWLISTED_UI_TYPES).toEqual(["ui.cashflow", "ui.comparison", "ui.draft", "plan.committed", "tool.failed"]);
  });

  it("accepts every allowlisted type", () => {
    for (const type of ALLOWLISTED_UI_TYPES) {
      expect(isAllowlistedUiComponentType(type)).toBe(true);
    }
  });

  it("rejects any type outside the allowlist, including an HTML-injection attempt", () => {
    const attempts = ["ui.raw_html", "<img src=x onerror=alert(1)>", "", "ui.cashflow ", "plan.Committed", 42, null, undefined];
    for (const attempt of attempts) {
      expect(isAllowlistedUiComponentType(attempt)).toBe(false);
    }
  });

  it("renderUiComponentEvent rejects a disallowed type and renders nothing", () => {
    const result = renderUiComponentEvent({ type: "ui.not_real", payload: { html: "<script>alert(1)</script>" }, key: "k1" });
    expect(result.accepted).toBe(false);
    expect(result.rendered).toBeNull();
  });

  it("renders tool.failed as plain text, never as injected markup", () => {
    const malicious = { message: "<img src=x onerror=alert(1)>đã lỗi" };
    const { rendered, accepted } = renderUiComponentEvent({ type: "tool.failed", payload: malicious, key: "k2" });
    expect(accepted).toBe(true);
    render(<>{rendered}</>);
    // The literal string renders as text content, not as a parsed <img> tag.
    expect(screen.getByRole("alert").textContent).toContain("<img src=x onerror=alert(1)>đã lỗi");
    expect(document.querySelector("img")).toBeNull();
  });

  it("rejects a ui.cashflow payload that doesn't match the expected shape", () => {
    const { rendered, accepted } = renderUiComponentEvent({
      type: "ui.cashflow",
      payload: { not_a_real_field: true },
      key: "k3",
    });
    expect(accepted).toBe(true); // type itself is allowlisted
    render(<>{rendered}</>);
    expect(screen.getByRole("alert").textContent).toContain("không hợp lệ");
  });
});
