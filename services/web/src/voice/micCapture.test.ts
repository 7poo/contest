import { afterEach, expect, it, vi } from "vitest";
import { encodePcm16, MAX_CAPTURE_SAMPLES, PCM_SAMPLE_RATE, PcmResampler, VoiceEndpoint } from "./micCapture";
import { openSileroVad } from "./sileroVad";

vi.mock("./sileroVad", () => ({ openSileroVad: vi.fn() }));
afterEach(() => vi.resetAllMocks());

it("resamples 44.1 kHz input without dropping fractional intervals at packet boundaries", () => {
  const raw = Float32Array.from({ length: 44_100 }, (_, index) => Math.sin(index / 10));
  const whole = new PcmResampler().push(raw, 44_100);
  const streaming = new PcmResampler();
  const chunks = [raw.subarray(0, 1024), raw.subarray(1024, 4095), raw.subarray(4095)];
  const streamed = chunks.flatMap((chunk) => Array.from(streaming.push(chunk, 44_100)));
  expect(whole.length).toBe(16_000);
  expect(streamed).toEqual(Array.from(whole));
  expect(Array.from(new Uint8Array(encodePcm16([Float32Array.of(-2, 0, 2)])))).toEqual([0, 128, 0, 0, 255, 127]);
});

it("emits only finalized utterances and drops stale audio on reset", () => {
  const onSpeechStart = vi.fn();
  const onUtterance = vi.fn();
  const endpoint = new VoiceEndpoint({ onSpeechStart, onUtterance });
  const silence = new Float32Array(PCM_SAMPLE_RATE * 0.65);
  const speech = new Float32Array(PCM_SAMPLE_RATE * 0.16).fill(0.12);
  endpoint.push(silence, PCM_SAMPLE_RATE);
  expect(onSpeechStart).not.toHaveBeenCalled();
  endpoint.push(speech, PCM_SAMPLE_RATE);
  expect(onSpeechStart).toHaveBeenCalledTimes(1);
  expect(onUtterance).not.toHaveBeenCalled();
  endpoint.reset();
  endpoint.push(silence, PCM_SAMPLE_RATE);
  expect(onUtterance).not.toHaveBeenCalled();
  endpoint.push(speech, PCM_SAMPLE_RATE);
  endpoint.push(silence, PCM_SAMPLE_RATE);
  expect(onUtterance).toHaveBeenCalledTimes(1);
  const utterance = new Int16Array(onUtterance.mock.calls[0][0]);
  expect(utterance[0]).toBe(0);
  expect(utterance.some((sample) => sample > 0)).toBe(true);
});

it("caps continuous speech at 30 seconds of PCM", () => {
  const onUtterance = vi.fn();
  const endpoint = new VoiceEndpoint({ onUtterance });
  endpoint.push(new Float32Array(MAX_CAPTURE_SAMPLES).fill(0.12), PCM_SAMPLE_RATE);
  expect(onUtterance).toHaveBeenCalledTimes(1);
  expect(onUtterance.mock.calls[0][0].byteLength).toBe(2 * 512 * Math.floor(MAX_CAPTURE_SAMPLES / 512));
});

it("keeps short pauses in one turn and finalizes after 700 ms of silence", () => {
  const onUtterance = vi.fn();
  const endpoint = new VoiceEndpoint({ speechStartMs: 64, silenceMs: 700, onUtterance });
  const speech = new Float32Array(512 * 9).fill(0.12);
  endpoint.push(speech, PCM_SAMPLE_RATE);
  endpoint.push(new Float32Array(512 * 15), PCM_SAMPLE_RATE);
  expect(onUtterance).not.toHaveBeenCalled();
  endpoint.push(speech, PCM_SAMPLE_RATE);
  endpoint.push(new Float32Array(512 * 21), PCM_SAMPLE_RATE);
  expect(onUtterance).not.toHaveBeenCalled();
  endpoint.push(new Float32Array(512), PCM_SAMPLE_RATE);
  expect(onUtterance).toHaveBeenCalledOnce();
});

it("can send a quiet utterance missed by VAD without replaying buffered audio", () => {
  const onUtterance = vi.fn();
  const endpoint = new VoiceEndpoint({ onUtterance });
  endpoint.push(new Float32Array(512 * 12).fill(0.01), PCM_SAMPLE_RATE);
  expect(onUtterance).not.toHaveBeenCalled();
  expect(endpoint.finish()).toBe(true);
  expect(endpoint.finish()).toBe(false);
  endpoint.push(new Float32Array(512 * 30), PCM_SAMPLE_RATE);
  expect(onUtterance).toHaveBeenCalledOnce();
});

it("uses Silero probabilities when ready and discards in-flight detections on abort", async () => {
  let finish!: (probability: number) => void;
  const dispose = vi.fn();
  const score = vi.fn(() => new Promise<number>((resolve) => { finish = resolve; }));
  vi.mocked(openSileroVad).mockResolvedValue({ score, reset: vi.fn(), dispose });
  const onSpeechStart = vi.fn();
  const onUtterance = vi.fn();
  const controller = new AbortController();
  const endpoint = new VoiceEndpoint({ speechThreshold: 2, speechStartMs: 32, onSpeechStart, onUtterance });
  expect(await endpoint.enableSilero(controller.signal)).toBe(true);
  endpoint.push(new Float32Array(512), PCM_SAMPLE_RATE);
  finish(0.9);
  await Promise.resolve();
  expect(onSpeechStart).toHaveBeenCalledOnce();
  endpoint.push(new Float32Array(512), PCM_SAMPLE_RATE);
  controller.abort();
  finish(0.9);
  await Promise.resolve();
  expect(dispose).toHaveBeenCalledOnce();
  expect(onUtterance).not.toHaveBeenCalled();
});

it("falls back to bounded RMS endpointing if the model fails during inference", async () => {
  const dispose = vi.fn();
  vi.mocked(openSileroVad).mockResolvedValue({
    score: vi.fn().mockRejectedValue(new Error("wasm failure")), reset: vi.fn(), dispose,
  });
  const onUtterance = vi.fn();
  const endpoint = new VoiceEndpoint({ speechStartMs: 32, silenceMs: 32, onUtterance });
  await endpoint.enableSilero(new AbortController().signal);
  endpoint.push(new Float32Array(512).fill(0.12), PCM_SAMPLE_RATE);
  endpoint.push(new Float32Array(512), PCM_SAMPLE_RATE);
  await Promise.resolve();
  expect(dispose).toHaveBeenCalledOnce();
  expect(onUtterance).toHaveBeenCalledOnce();
});
