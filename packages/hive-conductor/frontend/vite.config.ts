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
    // Never base64-inline font subsets into CSS: SecurityHeadersMiddleware
    // enforces `font-src 'self'`, which rejects `data:font/*` URIs.
    // Returning `undefined` for non-font assets keeps Vite's default 4KB limit.
    assetsInlineLimit: (filePath) =>
      /\.(woff2?|ttf|otf|eot)$/i.test(filePath) ? false : undefined,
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
