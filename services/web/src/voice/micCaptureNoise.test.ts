import { afterEach, expect, it, vi } from "vitest";
import { VoiceEndpoint } from "./micCapture";
import { openSileroVad } from "./sileroVad";

vi.mock("./sileroVad", () => ({ openSileroVad: vi.fn() }));
afterEach(() => vi.resetAllMocks());
const controller = () => new AbortController();
async function frames(endpoint: VoiceEndpoint, count: number, amplitude: number) {
  for (let i = 0; i < count; i++) { endpoint.push(new Float32Array(512).fill(amplitude), 16000); await Promise.resolve(); }
}

it("does not automatically send or interrupt on loud background when speech detection is unavailable", async () => {
  vi.mocked(openSileroVad).mockRejectedValue(new Error("unavailable"));
  const start = vi.fn(), send = vi.fn(), mode = vi.fn();
  const endpoint = new VoiceEndpoint({ requireSpeechModel: true, onSpeechStart: start, onUtterance: send, onDetectionMode: mode });
  expect(await endpoint.enableSilero(controller().signal)).toBe(false);
  await frames(endpoint, 80, .2);
  await frames(endpoint, 30, 0);
  expect(start).not.toHaveBeenCalled(); expect(send).not.toHaveBeenCalled();
  expect(mode).toHaveBeenLastCalledWith("manual");
  expect(endpoint.finish()).toBe(true);
  expect(send).toHaveBeenCalledOnce();
});

it("uses speech evidence instead of amplitude, preserving very quiet speech and its beginning", async () => {
  vi.mocked(openSileroVad).mockResolvedValue({
    score: vi.fn(async (frame) => frame[0] ? .9 : .01), reset: vi.fn(), dispose: vi.fn(),
  });
  const start = vi.fn(), send = vi.fn();
  const endpoint = new VoiceEndpoint({ requireSpeechModel: true, speechStartMs: 160, speechProbability: .65,
    continueProbability: .4, silenceMs: 160, onSpeechStart: start, onUtterance: send });
  await endpoint.enableSilero(controller().signal);
  await frames(endpoint, 5, .003);
  expect(start).toHaveBeenCalledOnce();
  await frames(endpoint, 6, 0);
  expect(send).toHaveBeenCalledOnce();
  expect(new Int16Array(send.mock.calls[0][0])[0]).toBeGreaterThan(0);
});

it("rejects short high-confidence bursts and loud low-confidence noise", async () => {
  const score = vi.fn(async () => .9);
  vi.mocked(openSileroVad).mockResolvedValue({ score, reset: vi.fn(), dispose: vi.fn() });
  const start = vi.fn(), send = vi.fn();
  const endpoint = new VoiceEndpoint({ requireSpeechModel: true, speechStartMs: 160, speechProbability: .65,
    onSpeechStart: start, onUtterance: send });
  await endpoint.enableSilero(controller().signal);
  for (let i = 0; i < 5; i++) {
    score.mockResolvedValue(.9); await frames(endpoint, 2, .5);
    score.mockResolvedValue(.1); await frames(endpoint, 4, .2);
  }
  expect(start).not.toHaveBeenCalled(); expect(send).not.toHaveBeenCalled();
});

it("discarding a muted segment ignores pending detection without destroying the model", async () => {
  const pending: ((probability: number) => void)[] = [];
  const dispose = vi.fn();
  vi.mocked(openSileroVad).mockResolvedValue({ score: vi.fn(() => new Promise<number>((resolve) => pending.push(resolve))), reset: vi.fn(), dispose });
  const start = vi.fn(), send = vi.fn();
  const endpoint = new VoiceEndpoint({ requireSpeechModel: true, speechStartMs: 32, onSpeechStart: start, onUtterance: send });
  await endpoint.enableSilero(controller().signal);
  endpoint.push(new Float32Array(512).fill(.1), 16000);
  endpoint.discard();
  pending.shift()!(.9); await Promise.resolve();
  expect(start).not.toHaveBeenCalled(); expect(dispose).not.toHaveBeenCalled();
  endpoint.push(new Float32Array(512).fill(.1), 16000);
  pending.shift()!(.9); await Promise.resolve();
  expect(start).toHaveBeenCalledOnce();
  endpoint.reset(); expect(dispose).toHaveBeenCalledOnce();
});

it("a failed model during a phrase does not silently finish that phrase with RMS", async () => {
  const score = vi.fn(async () => .9);
  vi.mocked(openSileroVad).mockResolvedValue({ score, reset: vi.fn(), dispose: vi.fn() });
  const send = vi.fn(), mode = vi.fn();
  const endpoint = new VoiceEndpoint({ requireSpeechModel: true, speechStartMs: 32, silenceMs: 32,
    onUtterance: send, onDetectionMode: mode });
  await endpoint.enableSilero(controller().signal);
  await frames(endpoint, 1, .1);
  score.mockRejectedValue(new Error("inference failed"));
  await frames(endpoint, 1, .1); await frames(endpoint, 30, 0);
  expect(mode).toHaveBeenLastCalledWith("manual");
  expect(send).not.toHaveBeenCalled();
});

it("an overloaded speech detector cannot fall back to automatic noise activation", async () => {
  vi.mocked(openSileroVad).mockResolvedValue({ score: vi.fn(() => new Promise<number>(() => {})), reset: vi.fn(), dispose: vi.fn() });
  const start = vi.fn(), send = vi.fn(), mode = vi.fn();
  const endpoint = new VoiceEndpoint({ requireSpeechModel: true, onSpeechStart: start, onUtterance: send, onDetectionMode: mode });
  await endpoint.enableSilero(controller().signal);
  endpoint.push(new Float32Array(512 * 40).fill(.4), 16000);
  expect(mode).toHaveBeenLastCalledWith("manual");
  expect(start).not.toHaveBeenCalled(); expect(send).not.toHaveBeenCalled();
});
