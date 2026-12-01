import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const apiTarget = process.env.API_PROXY_TARGET || "http://127.0.0.1:8000";

export default defineConfig({
  cacheDir: "/tmp/alita-vite-cache",
  plugins: [react()],
  server: {
    // Same-origin API access keeps the session cookie first-party.
    proxy: {
      "/api": { target: apiTarget, changeOrigin: false, xfwd: true },
      "/health": { target: apiTarget, changeOrigin: false, xfwd: true },
    },
  },
  preview: {
    proxy: {
      "/api": { target: apiTarget, changeOrigin: false, xfwd: true },
      "/health": { target: apiTarget, changeOrigin: false, xfwd: true },
    },
  },
  test: {
    environment: "jsdom",
  },
});
