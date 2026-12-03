/**
 * Real-browser voice conversation check: Chrome's fake microphone plays a WAV file, the app
 * records it (getUserMedia/AudioContext), sends 16 kHz PCM16 WAV to /voice/transcribe, sends the
 * transcript as one turn to /agent/turns (from_voice), shows the user's words and the
 * assistant's reply, then asks /agent/speak for the spoken reply.
 *
 * Needs: scripts/run-local.ps1 running (API with voice models on :8000, vite on :5173) and a
 * speech WAV. Not in CI (needs models + Chrome), same as layout.spec.mjs.
 *
 *   VOICE_WAV=../../evals/asr_bench/data/finance_tts/F02_vais1000.wav \
 *   EXPECT_TEXT="điện thoại" EXPECT_REPLY="25.000.000 đ" node e2e/voice.spec.mjs
 */
import assert from "node:assert/strict";
import path from "node:path";
import { chromium } from "playwright-core";

const wav = path.resolve(process.env.VOICE_WAV || "../../evals/asr_bench/data/finance_tts/F02_vais1000.wav");
const expectText = process.env.EXPECT_TEXT || "điện thoại";
const expectReply = process.env.EXPECT_REPLY || "25.000.000 đ";
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe",
  args: [
    "--use-fake-ui-for-media-stream",
    "--use-fake-device-for-media-stream",
    `--use-file-for-fake-audio-capture=${wav}`,
    "--autoplay-policy=no-user-gesture-required",
  ],
});
try {
  const context = await browser.newContext({ permissions: ["microphone"] });
  const page = await context.newPage();
  const calls = { transcribe: [], turns: [], speak: [] };
  page.on("request", (req) => {
    for (const key of Object.keys(calls)) {
      const route = { transcribe: "/voice/transcribe", turns: "/agent/turns", speak: "/agent/speak" }[key];
      if (req.url().includes(route)) calls[key].push(req);
    }
  });
  const speakStatus = [];
  page.on("response", (res) => {
    if (res.url().includes("/agent/speak")) speakStatus.push(res.status());
  });
  await page.goto(process.env.WEB_URL || "http://127.0.0.1:5173/");
  await page.getByRole("button", { name: "Tạo phiên demo" }).click();
  await page.getByLabel("Nhập câu hỏi cho trợ lý").waitFor({ timeout: 10_000 });

  await page.getByRole("button", { name: "Bắt đầu nói" }).click();
  await page.getByRole("button", { name: "Dừng và gửi" }).waitFor({ timeout: 5000 });
  await page.waitForTimeout(Number(process.env.RECORD_MS || 2800)); // fake mic loops the file
  if (await page.getByRole("button", { name: "Dừng và gửi" }).count()) {
    await page.getByRole("button", { name: "Dừng và gửi" }).click(); // unless it already ended by itself
  }

  const transcript = page.locator(".transcript");
  await transcript.locator(".chat-bubble--assistant").first().waitFor({ timeout: 30_000 });
  const userText = await transcript.locator(".chat-bubble--user").first().textContent();
  const reply = await transcript.locator(".chat-bubble--assistant").first().textContent();
  console.log("heard:", JSON.stringify(userText));
  console.log("reply:", JSON.stringify(reply));
  assert.ok(userText.includes(expectText), `expected "${expectText}" in "${userText}"`);
  assert.ok(reply.includes(expectReply), `expected "${expectReply}" in "${reply}"`);

  assert.equal(calls.transcribe.length, 1, "one upload per utterance");
  const body = calls.transcribe[0].postDataBuffer();
  assert.equal(body.subarray(0, 4).toString("ascii"), "RIFF");
  assert.equal(body.readUInt32LE(24), 16000, "browser must send 16 kHz");
  assert.equal(calls.turns.length, 1, "the transcript becomes exactly one turn");
  assert.equal(JSON.parse(calls.turns[0].postData()).from_voice, true);

  await page.waitForTimeout(1500);
  console.log("speak calls:", calls.speak.length, "statuses:", speakStatus.join(","));
  assert.ok(calls.speak.length >= 1, "the reply is spoken (or at least requested)");
  console.log("voice conversation e2e OK");
} finally {
  await browser.close();
}
