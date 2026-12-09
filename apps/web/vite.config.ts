/// <reference types="vitest/config" />
import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    // Same origin in dev, as in production behind the reverse proxy (ADR-0006): the session
    // cookie and the CSRF checks rely on it. No changeOrigin: it would only rewrite Host;
    // Set-Cookie passes through unchanged either way.
    proxy: {
      "/api": { target: `http://127.0.0.1:${process.env.BENCHPRESS_WEB_API_PORT ?? "8000"}` },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test-setup.ts"],
    // Without this Vitest returns an empty string for CSS, even for `?raw` imports, and the
    // token tests would read nothing.
    css: { include: [/[\\/]src[\\/].*\.css(?:\?|$)/] },
  },
});
