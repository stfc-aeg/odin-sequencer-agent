import react from "@vitejs/plugin-react";
import { resolve } from "node:path";
import { defineConfig } from "vite";
import dts from "vite-plugin-dts";

import packageJson from "./package.json" with { type: "json" };

// Packages provided by the app using the library, or installed with it: not bundled
const external = [
  ...Object.keys(packageJson.peerDependencies),
  ...Object.keys(packageJson.dependencies),
];

// The library published to npm: the chat component, the hook and the protocol types
export default defineConfig({
  plugins: [
    react(),
    dts({ tsconfigPath: "./tsconfig.lib.json", entryRoot: "src/lib", exclude: ["src/**/*.test.ts", "src/**/*.test.tsx", "src/test"] }),
  ],
  // The app's public files, e.g. its icon, are not part of the library
  publicDir: false,
  build: {
    outDir: "dist",
    lib: {
      entry: resolve(import.meta.dirname, "src/lib/index.ts"),
      formats: ["es"],
      fileName: "odin-sequencer-agent",
      cssFileName: "odin-sequencer-agent",
    },
    rollupOptions: {
      external: (id) => external.some((name) => id === name || id.startsWith(`${name}/`)),
    },
    sourcemap: true,
  },
});
