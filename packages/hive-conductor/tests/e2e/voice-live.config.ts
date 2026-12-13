import { dirname, resolve } from "node:path";
import { defineConfig } from "@playwright/test";

// Resolved against this file, whatever the invoking shell"s cwd is.
const HERE = dirname(__filename);

// Local lane for `voice-live-control.spec.ts` (#2810): serves THIS worktree's
// SPA with Vite (the dev server proxies /v1 and /health to the Conductor on
// localhost:8101, per `frontend/vite.config.ts`) and drives the plate through
// the real login + intercepted provider boundary. CI does not need this
// config — `hive-conductor-e2e-ui` builds the branch's SPA into the harness
// image and runs every `*.spec.ts` under the shared `playwright.config.ts`.
//
//   cd packages/hive-conductor/tests/e2e
//   npx playwright test --config voice-live.config.ts

const PORT = 8109;
const BASE_URL = process.env.HIVE_BASE_URL || `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: ".",
  testMatch: "voice-live-control.spec.ts",
  timeout: 90_000,
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: BASE_URL, headless: true },
  webServer: process.env.HIVE_BASE_URL
    ? undefined
    : {
        command: "npm run dev -- --port 8109 --strictPort --host 127.0.0.1", // DevSkim: ignore DS162092 -- ephemeral test-only loopback server.
        url: BASE_URL, // DevSkim: ignore DS162092 -- test-only loopback URL.
        reuseExistingServer: true,
        timeout: 120_000,
        cwd: resolve(HERE, "../../frontend"), // absolute on purpose: relative cwd makes Playwright's /bin/sh spawn fail with ENOENT
      },
  projects: [{ name: "chromium", use: { browserName: "chromium" } }],
});
