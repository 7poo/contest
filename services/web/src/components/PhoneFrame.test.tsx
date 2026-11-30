// @vitest-environment jsdom
import { afterEach, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";
import PhoneFrame from "./PhoneFrame";

afterEach(() => cleanup());

it("mounts the voice activity indicator around the phone notch while listening", () => {
  const { container } = render(
    <PhoneFrame voiceState="listening" voiceLevel={0.8}>
      <main>demo</main>
    </PhoneFrame>,
  );

  const indicator = container.querySelector(".phone-frame-voice-indicator--listening");
  expect(indicator).not.toBeNull();
  expect(indicator?.getAttribute("aria-hidden")).toBe("true");
  expect(indicator?.querySelectorAll(".voice-indicator-bars span")).toHaveLength(3);
});

it("keeps the decorative voice indicator out of the DOM while idle", () => {
  const { container } = render(
    <PhoneFrame voiceState="idle">
      <main>demo</main>
    </PhoneFrame>,
  );

  expect(container.querySelector(".phone-frame-voice-indicator")).toBeNull();
});
