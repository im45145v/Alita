import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  cacheDir: "/tmp/alita-vite-cache",
  plugins: [react()],
  test: {
    environment: "jsdom",
  },
});
