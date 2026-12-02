/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { readFile } from "node:fs/promises";

declare const process: { env: Record<string, string | undefined> };

const devVadModel = new URL("../voice_call/models/silero_vad.onnx", import.meta.url);

export default defineConfig({
  optimizeDeps: { exclude: ["onnxruntime-web/wasm"] },
  plugins: [react(), {
    name: "fintwin-local-vad-model",
    configureServer(server) {
      server.middlewares.use(async (req, res, next) => {
        if (req.url !== "/voice-models/silero_vad.onnx" || req.method !== "GET") return next();
        try {
          const bytes = await readFile(devVadModel);
          res.setHeader("Content-Type", "application/octet-stream");
          res.setHeader("X-Content-Type-Options", "nosniff");
          res.end(bytes);
        } catch {
          res.statusCode = 404;
          res.end();
        }
      });
    },
  }],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: process.env.FINTWIN_DEV_API_ORIGIN || "http://127.0.0.1:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
  test: {
    // e2e/ holds a standalone playwright-core script (npm run test:e2e), not
    // a vitest suite — exclude it so `npm test` only runs unit tests.
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
