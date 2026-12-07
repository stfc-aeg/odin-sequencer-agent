/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The standalone agent app, served by the agent with [web] static_path
export default defineConfig({
  plugins: [react()],
  // Relative paths, so that the app can be served from any path
  base: "./",
  build: {
    outDir: "dist-app",
    // Most of the app is react-dom and odin-react, which is one bundle that can't be tree-shaken.
    // It is served by the agent on the local network, so it is not split into chunks
    chunkSizeWarningLimit: 1000,
  },
  server: {
    proxy: {
      // The agent's WebSocket, at its default port. The Host header is left as the dev server's,
      // so that the agent's Origin check accepts the connection
      "/ws": { target: "ws://127.0.0.1:8090", ws: true },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    // odin-react imports its own CSS, so it is processed by Vite rather than loaded by Node
    server: { deps: { inline: ["@dssg/odin-react"] } },
  },
});
