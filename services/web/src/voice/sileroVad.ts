import { env, InferenceSession, Tensor } from "onnxruntime-web/wasm";

const MODEL_URL = "/voice-models/silero_vad.onnx";
const MODEL_BYTES = 643_854;
const MODEL_SHA256 = "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6";

export interface SileroVad {
  score(frame: Float32Array): Promise<number>;
  reset(): void;
  dispose(): void;
}

/** The k2-fsa Silero v4 model takes one 512-sample 16 kHz frame and two recurrent states. */
export async function openSileroVad(signal: AbortSignal): Promise<SileroVad> {
  const fetchSignal = AbortSignal.any([signal, AbortSignal.timeout(8_000)]);
  const response = await fetch(MODEL_URL, { signal: fetchSignal, credentials: "omit", redirect: "error" });
  if (!response.ok || response.headers.get("Content-Type")?.split(";")[0] !== "application/octet-stream") {
    throw new Error("Unavailable Silero VAD model");
  }
  const bytes = await response.arrayBuffer();
  if (bytes.byteLength !== MODEL_BYTES) throw new Error("Invalid Silero VAD model size");
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  const hash = Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("");
  if (hash !== MODEL_SHA256) throw new Error("Invalid Silero VAD model digest");
  signal.throwIfAborted();

  env.wasm.numThreads = 1;
  env.wasm.initTimeout = 8_000;
  const session = await InferenceSession.create(bytes, { executionProviders: ["wasm"] });
  const makeState = () => ({ h: new Float32Array(128), c: new Float32Array(128) });
  let state = makeState();
  let pending: ReturnType<typeof session.run> | undefined;
  let disposed = false;

  const vad: SileroVad = {
    async score(frame) {
      const current = state;
      const inputs = {
        x: new Tensor("float32", frame, [1, 512]),
        h: new Tensor("float32", current.h, [2, 1, 64]),
        c: new Tensor("float32", current.c, [2, 1, 64]),
      };
      pending = session.run(inputs);
      const outputs = await pending;
      try {
        const probability = Number(outputs.prob.data[0]);
        if (!Number.isFinite(probability) || probability < 0 || probability > 1) {
          throw new Error("Invalid Silero VAD probability");
        }
        current.h.set(outputs.new_h.data as Float32Array);
        current.c.set(outputs.new_c.data as Float32Array);
        return probability;
      } finally {
        for (const tensor of Object.values(outputs)) tensor.dispose();
      }
    },
    reset() {
      state = makeState();
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      void Promise.resolve(pending).catch(() => {}).then(() => session.release()).catch(() => {});
    },
  };
  try {
    signal.throwIfAborted();
    // Initialize the execution provider before starting to classify microphone frames.
    await vad.score(new Float32Array(512));
    vad.reset();
    signal.throwIfAborted();
    return vad;
  } catch (cause) {
    vad.dispose();
    throw cause;
  }
}
