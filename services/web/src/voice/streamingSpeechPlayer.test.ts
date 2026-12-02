import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { StreamingSpeechPlayer } from "./streamingSpeechPlayer";

class FakeSource {
  buffer?: { duration: number; samples: Float32Array };
  onended: (() => void) | null = null;
  playbackRate = { value: 1 };
  connect = vi.fn();
  disconnect = vi.fn();
  start = vi.fn();
  stop = vi.fn();
}

class FakeAudioContext {
  currentTime = 0;
  destination = {};
  state = "suspended";
  resume = vi.fn(async () => { this.state = "running"; });
  close = vi.fn(async () => { this.state = "closed"; });
  sources: FakeSource[] = [];

  createBuffer(channels: number, length: number, sampleRate: number) {
    expect(channels).toBe(1);
    expect(sampleRate).toBe(24_000);
    const samples = new Float32Array(length);
    return { duration: length / sampleRate, samples, getChannelData: () => samples };
  }

  createBufferSource() {
    const source = new FakeSource();
    this.sources.push(source);
    return source;
  }
}

function streamResponse(stream: ReadableStream<Uint8Array>): Response {
  return new Response(stream, { headers: { "Content-Type": "application/octet-stream" } });
}

const turn = { turn_id: 7, snapshot_id: "snapshot" };
let context: FakeAudioContext;
let player: StreamingSpeechPlayer;

beforeEach(() => {
  context = new FakeAudioContext();
  vi.stubGlobal("window", { AudioContext: class { constructor() { return context; } } });
  player = new StreamingSpeechPlayer();
});

afterEach(() => {
  player.dispose();
  vi.unstubAllGlobals();
});

it("unlocks in the calling gesture and plays authenticated PCM across odd chunk boundaries", async () => {
  const unlock = player.unlock();
  expect(context.resume).toHaveBeenCalledOnce();
  expect(await unlock).toBe(true);
  const fetch = vi.fn().mockResolvedValue(streamResponse(new ReadableStream({
    start(controller) {
      controller.enqueue(new Uint8Array([0x00]));
      controller.enqueue(new Uint8Array([0x80, 0xff, 0x7f]));
      controller.close();
    },
  })));
  vi.stubGlobal("fetch", fetch);
  const onPlaying = vi.fn();
  const result = player.play("session-token", turn, onPlaying);
  await vi.waitFor(() => expect(context.sources).toHaveLength(1));
  expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/\/voice\/speech$/), expect.objectContaining({
    method: "POST",
    headers: { Authorization: "Bearer session-token", "Content-Type": "application/json" },
    body: JSON.stringify(turn),
  }));
  expect(context.sources[0].buffer?.samples).toEqual(new Float32Array([-1, 32767 / 32768]));
  expect(onPlaying).toHaveBeenCalledOnce();
  context.sources[0].onended?.();
  expect(await result).toBe("completed");
});

it("bounds the audio queue and refills it when the oldest source finishes", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(streamResponse(new ReadableStream({
    start(controller) {
      controller.enqueue(new Uint8Array(24_000 * 2));
      controller.close();
    },
  }))));
  const result = player.play("session-token", turn);
  await vi.waitFor(() => expect(context.sources).toHaveLength(8));
  context.sources[0].onended?.();
  await vi.waitFor(() => expect(context.sources).toHaveLength(9));
  player.stop();
  expect(await result).toBe("stopped");
  for (const source of context.sources.slice(1)) {
    expect(source.stop).toHaveBeenCalledOnce();
    expect(source.disconnect).toHaveBeenCalledOnce();
  }
});

it("flushes scheduled audio and aborts a pending streaming read on stop", async () => {
  const cancel = vi.fn();
  const fetch = vi.fn().mockResolvedValue(streamResponse(new ReadableStream({
    start(controller) {
      controller.enqueue(new Uint8Array(4_800));
    },
    cancel,
  })));
  vi.stubGlobal("fetch", fetch);
  const result = player.play("session-token", turn);
  await vi.waitFor(() => expect(context.sources).toHaveLength(1));
  player.stop();
  expect(context.sources[0].stop).toHaveBeenCalledOnce();
  expect(context.sources[0].disconnect).toHaveBeenCalledOnce();
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  expect(await result).toBe("stopped");
  expect(cancel).toHaveBeenCalledOnce();
});

it("discards a stale response when a newer playback has superseded it", async () => {
  let respond!: (response: Response) => void;
  const fetch = vi.fn()
    .mockReturnValueOnce(new Promise<Response>((resolve) => { respond = resolve; }))
    .mockResolvedValueOnce(new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", fetch);
  const first = player.play("session-token", turn);
  await vi.waitFor(() => expect(fetch).toHaveBeenCalledOnce());
  const second = player.play("session-token", { ...turn, turn_id: 8 });
  const cancel = vi.fn();
  respond(streamResponse(new ReadableStream({
    start(controller) { controller.enqueue(new Uint8Array(4_800)); },
    cancel,
  })));
  expect(await first).toBe("stopped");
  expect(await second).toBe("unavailable");
  expect(context.sources).toHaveLength(0);
  expect(cancel).toHaveBeenCalledOnce();
});

it("returns unavailable and flushes audio when the stream ends with half a sample", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(streamResponse(new ReadableStream({
    start(controller) {
      controller.enqueue(new Uint8Array([0, 0, 0]));
      controller.close();
    },
  }))));
  expect(await player.play("session-token", turn)).toBe("unavailable");
  expect(context.sources).toHaveLength(1);
  expect(context.sources[0].stop).toHaveBeenCalledOnce();
});
