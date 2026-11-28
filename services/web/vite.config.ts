/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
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
