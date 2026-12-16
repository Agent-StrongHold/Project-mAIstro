import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// VITE_BASE_PATH lets the gateway serve the app at a sub-path (e.g. /pm/) without
// 404ing on assets. Defaults to "/" so dev + standalone builds are unaffected.
// Declared inline to keep the frontend tsconfig free of an @types/node dependency
// (vite.config.ts runs in Node, but the rest of the frontend is browser-targeted).
declare const process: { env: Record<string, string | undefined> };
const basePath = process.env.VITE_BASE_PATH || "/";

export default defineConfig({
  base: basePath,
  plugins: [react()],
  build: {
    // Keep self-hosted @fontsource .woff2 subsets as same-origin files rather
    // than data: URIs so strict `font-src 'self'` CSP headers never reject them.
    assetsInlineLimit: 0,
  },
  server: {
    proxy: {
      "/v1": {
        target: "http://localhost:8101",  // DevSkim: ignore DS162092 until 2027-12-31
        changeOrigin: true,
      },
      "/health": {
        target: "http://localhost:8101",  // DevSkim: ignore DS162092 until 2027-12-31
        changeOrigin: true,
      },
    },
  },
});
