/**
 * Run with the API and a Vite server started with VITE_FINTWIN_LOCAL_VOICE_ENABLED=1.
 * Speech boundaries use synthetic audio; the demo session and financial turn use the real API.
 * To also check duplex, start Vite with VITE_FINTWIN_DUPLEX_VOICE_ENABLED=1 and run
 * this script with VOICE_E2E_DUPLEX=1.
 */
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { chromium } from "playwright-core";

const WEB_URL = process.env.WEB_URL || "http://127.0.0.1:5173/";
const QUESTION = "Tóm tắt tài chính";
const CHECK_DUPLEX = process.env.VOICE_E2E_DUPLEX === "1";
const executablePath = [
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/usr/bin/google-chrome",
  "/usr/bin/google-chrome-stable",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
].find((path) => path && existsSync(path));
const browser = await chromium.launch({ executablePath, headless: true });

try {
  const page = await browser.newPage({ viewport: { width: 375, height: 812 } });
  // Oscillator fixtures exercise level endpointing when the optional speech model is absent.
  await page.route("**/voice-models/silero_vad.onnx", (route) => route.fulfill({ status: 404 }));
  page.setDefaultTimeout(12_000);
  const pageErrors = [];
  const transcriptions = [];
  const playbacks = [];
  let realtimeRequests = 0;
  let emptyTranscript = false;
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.endsWith("/realtime/session")) realtimeRequests += 1;
  });

  await page.addInitScript(() => {
    window.voiceTest = { track: null, starts: 0, stops: 0, capturedFrames: 0, duplex: false };
    if (window.speechSynthesis) window.speechSynthesis.getVoices = () => [];
    const createBufferSource = AudioContext.prototype.createBufferSource;
    AudioContext.prototype.createBufferSource = function () {
      const source = createBufferSource.call(this);
      const start = source.start;
      const stop = source.stop;
      source.start = function (...args) {
        window.voiceTest.starts += 1;
        return start.apply(this, args);
      };
      source.stop = function (...args) {
        window.voiceTest.stops += 1;
        return stop.apply(this, args);
      };
      return source;
    };

    const Worklet = window.AudioWorkletNode;
    window.AudioWorkletNode = class extends Worklet {
      constructor(context, name, options) {
        super(context, name, options);
        if (name === "fintwin-pcm-capture") {
          this.port.addEventListener("message", () => { window.voiceTest.capturedFrames += 1; });
        }
      }
    };

    navigator.mediaDevices.getUserMedia = async () => {
      if (window.voiceTest.denyMic) throw new DOMException("Denied", "NotAllowedError");
      window.voiceTest.capturedFrames = 0;
      const context = new AudioContext();
      const destination = context.createMediaStreamDestination();
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      gain.gain.value = window.voiceTest.duplex ? 0 : 0.4;
      oscillator.frequency.value = 440;
      oscillator.connect(gain);
      gain.connect(destination);
      oscillator.start();
      await context.resume();
      window.voiceTest.speak = (seconds = 0.35) => {
        gain.gain.setValueAtTime(0.4, context.currentTime);
        gain.gain.setValueAtTime(0, context.currentTime + seconds);
      };
      const [track] = destination.stream.getAudioTracks();
      window.voiceTest.track = track;
      const stop = track.stop;
      track.stop = function () {
        if (context.state !== "closed") void context.close();
        return stop.call(this);
      };
      return destination.stream;
    };
  });

  await page.route("**/voice/transcribe", async (route) => {
    const request = route.request();
    const headers = await request.allHeaders();
    const pcm = request.postDataBuffer();
    transcriptions.push({
      authenticated: headers.authorization?.startsWith("Bearer "),
      contentType: headers["content-type"],
      bytes: pcm?.length,
      nonSilent: pcm?.some((byte) => byte !== 0),
    });
    await route.fulfill({ json: { transcript: emptyTranscript ? "" : QUESTION } });
  });
  await page.route("**/voice/speech", async (route) => {
    const request = route.request();
    playbacks.push({
      authenticated: (await request.allHeaders()).authorization?.startsWith("Bearer "),
      body: request.postDataJSON(),
    });
    if (playbacks.length === 2) {
      await route.fulfill({ status: 503, json: { detail: "Speech unavailable" } });
    } else {
      await route.fulfill({ contentType: "application/octet-stream", body: Buffer.alloc(24_000 * 2 * 8) });
    }
  });

  await page.goto(WEB_URL);
  await page.getByRole("button", { name: "Tạo phiên demo" }).click();
  await page.getByRole("heading", { name: /Chào bạn, mình có thể giúp gì/ }).waitFor();

  async function submitVoiceTurn() {
    const response = page.waitForResponse((candidate) =>
      candidate.request().method() === "POST" && new URL(candidate.url()).pathname.endsWith("/agent/turns"),
    );
    await page.getByRole("button", { name: "Bắt đầu nói", exact: true }).click();
    await page.waitForFunction(() => window.voiceTest.capturedFrames >= 10);
    await page.getByRole("button", { name: "Dừng nghe và gửi", exact: true }).click();
    const result = await response;
    assert.equal(result.status(), 200);
    assert.equal(result.request().postDataJSON().input_text, QUESTION);
    assert.equal(await page.evaluate(() => window.voiceTest.track.readyState), "ended");
    return result.json();
  }

  const accepted = await submitVoiceTurn();
  const event = accepted.events.find((candidate) => candidate.type === "ui.cashflow");
  assert.ok(event, "the agent did not return the financial summary card");
  await page.getByRole("heading", { name: `Tổng quan tài chính đến ${event.payload.horizon_date}` }).waitFor();

  const stopPlayback = page.getByRole("button", { name: "Dừng phát", exact: true });
  await page.waitForFunction(() => window.voiceTest.starts > 0);
  await stopPlayback.click();
  await page.waitForFunction(() => window.voiceTest.stops > 0);
  await stopPlayback.waitFor({ state: "hidden" });
  assert.deepEqual(playbacks[0], {
    authenticated: true,
    body: { turn_id: accepted.turn_id, snapshot_id: accepted.snapshot_id },
  });

  const second = await submitVoiceTurn();
  await page.locator(".voice-status").getByText(/đọc câu trả lời trong chat/i).waitFor();
  await page.getByText(second.assistant_text, { exact: true }).last().waitFor();
  assert.ok(await page.getByRole("heading", { name: `Tổng quan tài chính đến ${event.payload.horizon_date}` }).isVisible());
  assert.deepEqual(playbacks[1], {
    authenticated: true,
    body: { turn_id: second.turn_id, snapshot_id: second.snapshot_id },
  });
  if (CHECK_DUPLEX) {
    await page.evaluate(() => { window.voiceTest.duplex = true; });
    await page.getByRole("button", { name: "Gọi trực tiếp", exact: true }).click();
    await page.waitForFunction(() => window.voiceTest.capturedFrames >= 10);
    const endCall = page.getByRole("button", { name: "Kết thúc cuộc gọi", exact: true });
    await endCall.waitFor();
    await page.locator(".voice-status").getByText(/chưa thấy tín hiệu từ mic/i).waitFor();

    let starts = await page.evaluate(() => window.voiceTest.starts);
    const stops = await page.evaluate(() => window.voiceTest.stops);
    await page.evaluate(() => window.voiceTest.speak());
    await page.waitForFunction((count) => window.voiceTest.starts > count, starts);
    assert.equal(playbacks.length, 3);
    const thirdTurnId = playbacks[2].body.turn_id;

    // This onset must cancel playback before the second utterance is finalized.
    await page.evaluate(() => window.voiceTest.speak());
    await page.waitForFunction((count) => window.voiceTest.stops > count, stops);
    assert.equal(transcriptions.length, 3);
    starts = await page.evaluate(() => window.voiceTest.starts);
    await page.waitForFunction((count) => window.voiceTest.starts > count, starts);
    assert.equal(playbacks.length, 4);
    assert.ok(playbacks[3].body.turn_id > thirdTurnId);

    emptyTranscript = true;
    const framesBeforeManualSend = await page.evaluate(() => {
      window.voiceTest.speak(2);
      return window.voiceTest.capturedFrames;
    });
    await page.waitForFunction((count) => window.voiceTest.capturedFrames >= count + 10, framesBeforeManualSend);
    await page.getByRole("button", { name: "Gửi câu vừa nói", exact: true }).click();
    await page.locator(".voice-status").getByText(/chưa nghe rõ lời nói/i).waitFor();
    assert.ok(await endCall.isVisible());
    assert.equal(playbacks.length, 4);

    await endCall.click();
    await page.waitForFunction(() => window.voiceTest.track.readyState === "ended");
    const startCall = page.getByRole("button", { name: "Gọi trực tiếp", exact: true });
    await page.evaluate(() => { window.voiceTest.denyMic = true; });
    await startCall.click();
    await page.locator(".voice-status").getByText(/mic đang bị chặn/i).waitFor();
    assert.ok(await startCall.isVisible());
  }
  assert.equal(transcriptions.length, CHECK_DUPLEX ? 5 : 2);
  for (const transmission of transcriptions) {
    assert.ok(transmission.authenticated);
    assert.equal(transmission.contentType, "application/octet-stream");
    assert.ok(transmission.bytes > 0 && transmission.bytes <= 30 * 16_000 * 2);
    assert.equal(transmission.bytes % 2, 0);
    assert.ok(transmission.nonSilent);
  }
  assert.equal(realtimeRequests, 0);
  assert.deepEqual(pageErrors, []);
  process.stdout.write("local voice browser flow: PCM capture, real agent response, playback stop and text fallback passed\n");
  if (CHECK_DUPLEX) {
    process.stdout.write("duplex browser flow: automatic turn, playback interruption and hangup passed\n");
  }
} finally {
  await browser.close();
}
