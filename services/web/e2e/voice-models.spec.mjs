/**
 * Real ASR and speech worker smoke test. Use the local voice demo URL and a
 * synthetic Vietnamese WAV asking "Mức chi an toàn là bao nhiêu?".
 */
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { chromium } from "playwright-core";

const wavPath = process.env.FINTWIN_VOICE_TEST_WAV;
assert.ok(wavPath && existsSync(wavPath), "set FINTWIN_VOICE_TEST_WAV to a synthetic WAV");
const wav = readFileSync(wavPath).toString("base64");
const duplex = process.env.VOICE_E2E_DUPLEX === "1";
const executablePath = [
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
].find((path) => path && existsSync(path));

const browser = await chromium.launch({ executablePath, headless: true });
try {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  page.setDefaultTimeout(35_000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.name));
  await page.addInitScript((fixture) => {
    window.fintwinVoiceProbe = { micEnd: false, audioStarts: 0 };
    const createSource = AudioContext.prototype.createBufferSource;
    AudioContext.prototype.createBufferSource = function () {
      const source = createSource.call(this);
      const start = source.start.bind(source);
      source.start = (...args) => {
        window.fintwinVoiceProbe.audioStarts++;
        return start(...args);
      };
      return source;
    };
    navigator.mediaDevices.getUserMedia = async () => {
      const context = new AudioContext();
      await context.resume();
      const input = createSource.call(context);
      const bytes = Uint8Array.from(atob(fixture), (byte) => byte.charCodeAt(0));
      input.buffer = await context.decodeAudioData(bytes.buffer);
      const destination = context.createMediaStreamDestination();
      input.connect(destination);
      const track = destination.stream.getAudioTracks()[0];
      const stop = track.stop.bind(track);
      track.stop = () => {
        stop();
        void context.close();
      };
      input.onended = () => {
        window.fintwinVoiceProbe.micEnd = true;
      };
      // Give the real AudioWorklet enough time to connect after getUserMedia.
      input.start(context.currentTime + 0.6);
      return destination.stream;
    };
  }, wav);

  await page.goto(process.env.WEB_URL || "http://127.0.0.1:5174/");
  await page.getByRole("button", { name: "Tạo phiên demo" }).click();
  const transcribe = page.waitForResponse((r) => new URL(r.url()).pathname.endsWith("/voice/transcribe"));
  const turn = page.waitForResponse((r) => new URL(r.url()).pathname.endsWith("/agent/turns"));
  const speech = page.waitForResponse((r) => new URL(r.url()).pathname.endsWith("/voice/speech"));
  if (duplex) {
    const vadModel = page.waitForResponse((r) => new URL(r.url()).pathname.endsWith("/silero_vad.onnx"));
    await page.getByRole("button", { name: "Gọi trực tiếp" }).click();
    assert.equal((await vadModel).status(), 200);
  } else {
    await page.getByRole("button", { name: "Bắt đầu nói" }).click();
    await page.getByRole("button", { name: "Dừng nghe và gửi" }).waitFor();
    await page.waitForFunction(() => window.fintwinVoiceProbe.micEnd);
    await page.getByRole("button", { name: "Dừng nghe và gửi" }).click();
  }
  assert.equal((await transcribe).status(), 200);
  const turnReply = await (await turn).json();
  assert.ok(turnReply.events.some((event) => event.type === "ui.cashflow"));
  assert.equal((await speech).status(), 200);
  await page.getByRole("heading", { name: /Tổng quan tài chính đến/ }).waitFor();
  await page.waitForFunction(() => window.fintwinVoiceProbe.audioStarts > 0);
  if (duplex) {
    await page.getByRole("button", { name: "Kết thúc cuộc gọi" }).click();
  } else {
    await page.getByRole("button", { name: "Dừng phát" }).click();
  }
  await page.getByRole("button", { name: "Bắt đầu nói" }).waitFor();
  assert.deepEqual(errors, []);
  console.log(`${duplex ? "duplex" : "push-to-talk"} real models: Zipformer, authenticated cashflow, VieNeu playback and stop passed`);
} finally {
  await browser.close();
}
