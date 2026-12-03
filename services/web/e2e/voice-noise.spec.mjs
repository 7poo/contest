/** Real browser Silero with synthetic noise; optional public speech fixture.
 * SPEECH_WAV_PATH: local WAV (not user audio), WEB_URL: running dev app.
 * This is a detector smoke test, not a Vietnamese recognition benchmark.
 */
import assert from "node:assert/strict";
import fs from "node:fs";
import { chromium } from "playwright-core";

const fixture = process.env.SPEECH_WAV_PATH ? fs.readFileSync(process.env.SPEECH_WAV_PATH).toString("base64") : null;
const executablePath = [process.env.CHROME_PATH, "C:/Program Files/Google/Chrome/Application/chrome.exe", "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(Boolean).find(fs.existsSync);
const browser = await chromium.launch({ executablePath, headless: true });
try {
  const page = await browser.newPage();
  await page.goto(process.env.WEB_URL || "http://127.0.0.1:5173/");
  const results = await page.evaluate(async (base64) => {
    const { VoiceEndpoint } = await import("/src/voice/micCapture.ts");
    let seed = 7;
    const random = () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296 * 2 - 1; };
    const inputs = [
      ["fan", Float32Array.from({ length: 64000 }, (_, i) => .06 * Math.sin(2 * Math.PI * 100 * i / 16000) + .015 * random())],
      ["keyboard", Float32Array.from({ length: 64000 }, (_, i) => i % 2080 < 560 ? .25 * random() : .002 * random())],
      ["hiss", Float32Array.from({ length: 64000 }, () => .06 * random())],
    ];
    if (base64) {
      const raw = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
      const ac = new AudioContext({ sampleRate: 16000 });
      const decoded = await ac.decodeAudioData(raw.buffer);
      await ac.close();
      if (decoded.sampleRate !== 16000) throw new Error("Fixture must decode at 16 kHz");
      inputs.push(["quiet_public_speech", Float32Array.from(decoded.getChannelData(0).slice(0, 64000), (x) => x * .1)]);
    }
    async function run(samples, strict, discard = false) {
      let starts = 0, turns = 0, mode = "rms";
      const controller = new AbortController();
      const endpoint = new VoiceEndpoint({
        requireSpeechModel: strict, speechStartMs: strict ? 160 : 64, speechProbability: .65, continueProbability: .4,
        silenceMs: 500, onSpeechStart: () => starts++, onUtterance: () => turns++, onDetectionMode: (value) => { mode = value; },
      });
      if (strict) {
        if (!await endpoint.enableSilero(controller.signal)) throw new Error("Real Silero did not load");
        if (discard) endpoint.discard();
      }
      const frames = new Float32Array(Math.ceil(samples.length / 512) * 512 + 16384);
      frames.set(samples);
      for (let i = 0; i < frames.length; i += 512) {
        endpoint.push(frames.slice(i, i + 512), 16000);
        if (strict) await new Promise((resolve) => setTimeout(resolve, 8));
      }
      await new Promise((resolve) => setTimeout(resolve, 100));
      const result = { starts, turns, mode };
      controller.abort();
      return result;
    }
    const rows = [];
    for (const [name, samples] of inputs) rows.push({ name, rmsFallback: await run(samples, false), speechVad: await run(samples, true), afterMute: await run(samples, true, true) });
    return rows;
  }, fixture);
  for (const row of results) console.log(JSON.stringify(row));
  for (const row of results) {
    assert.equal(row.speechVad.mode, "speech"); assert.equal(row.afterMute.mode, "speech");
    if (row.name === "quiet_public_speech") { assert(row.speechVad.starts > 0); assert(row.afterMute.starts > 0); }
    else { assert.equal(row.speechVad.starts, 0); assert.equal(row.afterMute.starts, 0); }
  }
  console.log("PASS real Silero detector smoke; no physical mic or STT quality measured");
} finally { await browser.close(); }
