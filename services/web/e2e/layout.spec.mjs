/**
 * Manual/local layout + keyboard smoke check for F02.4 (mobile-first single
 * column, no horizontal overflow, keyboard usability, >=44x44px tap
 * targets). This is a lightweight script using `playwright-core` against a
 * locally running system Chrome — not the `@playwright/test` framework —
 * so it needs no new npm dependency or browser download. Run it against a
 * dev server or the Docker web container:
 *
 *   npm run dev            # in one terminal
 *   WEB_URL=http://127.0.0.1:5173/ npm run test:e2e   # in another
 *
 * It is NOT wired into CI (F01.4 keeps CI to the skeleton gate: npm ci,
 * typecheck, build, unit test) and it is not a substitute for the full F09
 * Playwright E2E suite (session A/B isolation, stale snapshot handling,
 * double confirm, etc.) — those depend on backend endpoints this slice
 * (F01–F02) does not touch.
 */
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe",
});
try {
  for (const width of [375, 1280]) {
    const page = await browser.newPage({ viewport: { width, height: 812 } });
    await page.goto(process.env.WEB_URL || "http://localhost:18080/");

    const base = await page.evaluate(() => ({
      viewport: document.documentElement.clientWidth,
      content: document.documentElement.scrollWidth,
    }));
    assert.equal(base.viewport, width);
    assert.ok(base.content <= width, "horizontal overflow at " + width + "px");

    // Keyboard: Tab should reach the splash "start session" button, Enter activates it.
    await page.keyboard.press("Tab");
    const startButton = page.getByRole("button", { name: "Tạo phiên demo" });
    await assertFocused(page, startButton);
    await page.keyboard.press("Enter");

    // This hits the real backend (via /api); if it's not reachable, stop here
    // for this viewport rather than asserting on an unreachable fixture.
    const greeting = page.getByText("Chào bạn, mình có thể giúp gì về tài chính hôm nay?");
    const splashError = page.locator(".splash-error");
    await Promise.race([
      greeting.waitFor({ timeout: 8000 }).catch(() => {}),
      splashError.waitFor({ timeout: 8000 }).catch(() => {}),
    ]);

    if (await greeting.isVisible().catch(() => false)) {
      // Keyboard-only turn: type a question, Enter sends it to the assistant (POST /agent/turns).
      await page.getByLabel("Nhập câu hỏi cho trợ lý").focus();
      await page.keyboard.type("tôi còn chi được bao nhiêu");
      await page.keyboard.press("Enter");
      await page.locator(".chat-bubble--assistant").first().waitFor({ timeout: 8000 });
      await page.getByText("đ", { exact: false }).first().waitFor({ timeout: 8000 });

      const overflowAfterAnswer = await page.evaluate(() => document.documentElement.scrollWidth);
      assert.ok(overflowAfterAnswer <= width, "horizontal overflow after answering at " + width + "px");

      const targets = await page.evaluate(() =>
        Array.from(document.querySelectorAll("button")).map((button) => {
          const rect = button.getBoundingClientRect();
          return { width: rect.width, height: rect.height };
        }),
      );
      assert.ok(targets.length > 0, "missing action buttons");
      assert.ok(
        targets.every((button) => button.width >= 44 && button.height >= 44),
        "touch target below 44px at " + width + "px",
      );
      console.log(width + "px: no overflow; greeting->answer flow OK; " + targets.length + " target(s) >= 44px");
    } else {
      console.log(width + "px: backend unreachable from this run, checked splash layout only");
    }

    await page.close();
  }
} finally {
  await browser.close();
}

async function assertFocused(page, locator) {
  const isFocused = await locator.evaluate((node) => node === document.activeElement);
  assert.ok(isFocused, "Tab did not reach the expected button");
}
