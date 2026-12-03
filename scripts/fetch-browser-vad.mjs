/** Download only the browser model pinned by size/hash in sileroVad.ts. No credentials. */
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";

const args = process.argv.slice(2);
function option(name, fallback) {
  const index = args.indexOf(name);
  if (index < 0) return fallback;
  if (!args[index + 1] || args[index + 1].startsWith("--")) throw new Error(`Missing ${name} value`);
  return args[index + 1];
}
const source = option("--source", "services/web/src/voice/sileroVad.ts");
const output = option("--output", "services/voice_call/models/silero_vad.onnx");
if (path.basename(output) !== "silero_vad.onnx") throw new Error("Output filename must be silero_vad.onnx");
const definition = await readFile(source, "utf8");
const expectedHash = definition.match(/MODEL_SHA256 = "([a-f0-9]{64})"/)?.[1];
const expectedSize = Number(definition.match(/MODEL_BYTES = ([0-9_]+)/)?.[1].replaceAll("_", ""));
if (!expectedHash || !expectedSize) throw new Error("Cannot read pinned VAD metadata");
const hash = (bytes) => createHash("sha256").update(bytes).digest("hex");
let existing;
try { existing = await readFile(output); } catch (error) { if (error.code !== "ENOENT") throw error; }
if (existing?.length === expectedSize && hash(existing) === expectedHash) {
  console.log("Browser VAD already matches pinned size and SHA-256.");
} else {
  const response = await fetch("https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx", { signal: AbortSignal.timeout(60_000) });
  if (!response.ok) throw new Error(`VAD download failed: HTTP ${response.status}`);
  const bytes = Buffer.from(await response.arrayBuffer());
  if (bytes.length !== expectedSize || hash(bytes) !== expectedHash) throw new Error("VAD download does not match pinned size/hash; not written");
  await mkdir(path.dirname(output), { recursive: true });
  await writeFile(output, bytes);
  console.log("Browser VAD downloaded and verified.");
}
