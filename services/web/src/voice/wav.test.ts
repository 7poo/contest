import { describe, expect, it } from "vitest";
import { concatChunks, downsample, encodeWav, peak, TARGET_RATE } from "./wav";

describe("wav packing for /voice/transcribe", () => {
  it("writes a 16 kHz mono PCM16 header the server accepts", () => {
    const buf = encodeWav(new Float32Array(1600));
    const view = new DataView(buf);
    const ascii = (o: number, n: number) =>
      String.fromCharCode(...new Uint8Array(buf, o, n));
    expect(ascii(0, 4)).toBe("RIFF");
    expect(ascii(8, 4)).toBe("WAVE");
    expect(view.getUint16(20, true)).toBe(1); // PCM
    expect(view.getUint16(22, true)).toBe(1); // mono
    expect(view.getUint32(24, true)).toBe(TARGET_RATE);
    expect(view.getUint16(34, true)).toBe(16);
    expect(view.getUint32(40, true)).toBe(3200);
    expect(buf.byteLength).toBe(44 + 3200);
  });

  it("clips out-of-range samples instead of wrapping", () => {
    const view = new DataView(encodeWav(new Float32Array([2, -2])));
    expect(view.getInt16(44, true)).toBe(32767);
    expect(view.getInt16(46, true)).toBe(-32768);
  });

  it("downsamples 48 kHz to 16 kHz with the right length", () => {
    const out = downsample(new Float32Array(48_000).fill(0.5), 48_000);
    expect(out.length).toBe(16_000);
    expect(out[100]).toBeCloseTo(0.5);
  });

  it("handles non-integer ratios (44.1 kHz)", () => {
    expect(downsample(new Float32Array(44_100), 44_100).length).toBe(16_000);
  });

  it("concatenates recorder chunks and measures peak", () => {
    const all = concatChunks([new Float32Array([0.1, -0.4]), new Float32Array([0.2])]);
    expect(Array.from(all)).toEqual([0.1, -0.4, 0.2].map(Math.fround));
    expect(peak(all)).toBeCloseTo(0.4);
  });
});
