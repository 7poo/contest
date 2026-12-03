/** UI/lifecycle only: silent synthetic mic, no STT/TTS provider quality claim.
 * Run with WEB_URL pointing at a dev app with local+duplex voice enabled.
 */
import assert from "node:assert/strict";
import { existsSync, mkdtempSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { chromium } from "playwright-core";

const folder = mkdtempSync(path.join(os.tmpdir(), "fintwin-call-ux-"));
const fixture = path.join(folder, "silent.wav");
const pcm = Buffer.alloc(16000 * 10 * 2);
const header = Buffer.alloc(44);
header.write("RIFF", 0); header.writeUInt32LE(pcm.length + 36, 4); header.write("WAVEfmt ", 8);
header.writeUInt32LE(16, 16); header.writeUInt16LE(1, 20); header.writeUInt16LE(1, 22);
header.writeUInt32LE(16000, 24); header.writeUInt32LE(32000, 28); header.writeUInt16LE(2, 32);
header.writeUInt16LE(16, 34); header.write("data", 36); header.writeUInt32LE(pcm.length, 40);
writeFileSync(fixture, Buffer.concat([header, pcm]));
const executablePath = [process.env.CHROME_PATH, "C:/Program Files/Google/Chrome/Application/chrome.exe", "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(Boolean).find(existsSync);
const browser = await chromium.launch({ executablePath, headless: true, args: [
  "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", `--use-file-for-fake-audio-capture=${fixture}`,
] });
try {
  for (const width of [375, 1280]) {
    const page = await browser.newPage({ viewport: { width, height: 812 } });
    await page.addInitScript(() => {
      window.__testVoiceTracks = [];
      const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = async (...args) => {
        const stream = await original(...args);
        window.__testVoiceTracks.push(...stream.getAudioTracks());
        return stream;
      };
    });
    await page.goto(process.env.WEB_URL || "http://127.0.0.1:5173/");
    await page.getByRole("button", { name: "Tạo phiên demo", exact: true }).click();
    await page.getByRole("button", { name: "Gọi trực tiếp", exact: true }).click();
    await page.getByText("Đang nghe bạn", { exact: true }).waitFor({ timeout: 20000 });
    assert.equal(await page.getByRole("textbox").count(), 0);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), false);
    for (const label of ["Tắt mic", "Gửi ngay", "Kết thúc cuộc gọi"]) {
      const box = await page.getByRole("button", { name: label, exact: true }).boundingBox();
      assert(box.width >= 44 && box.height >= 44);
    }
    await page.screenshot({ path: path.join(folder, `voice-${width}.png`) });
    await page.getByRole("button", { name: "Tắt mic", exact: true }).click();
    await page.getByText("Mic đang tắt", { exact: true }).waitFor();
    assert(await page.evaluate(() => window.__testVoiceTracks.every((track) => !track.enabled)));
    await page.getByRole("button", { name: "Bật mic", exact: true }).click();
    assert(await page.evaluate(() => window.__testVoiceTracks.every((track) => track.enabled)));
    await page.getByRole("button", { name: "Kết thúc cuộc gọi", exact: true }).click();
    await page.getByRole("textbox").waitFor();
    assert(await page.evaluate(() => window.__testVoiceTracks.every((track) => track.readyState === "ended")));
    assert.equal(await page.getByRole("button", { name: "Gọi trực tiếp", exact: true }).evaluate((button) => button === document.activeElement), true);
    console.log(`PASS ${width}px: no overflow, 44px controls, muted tracks, release and focus on end`);
    await page.close();
  }
  console.log(`Screenshots: ${folder}`);
} finally { await browser.close(); }
