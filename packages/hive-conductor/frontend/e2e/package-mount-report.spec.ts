// core.shell ↔ package-contribution mount honesty (#2862).
//
// The shell renders package-contributed routes (Design Studio, Deck Builder)
// only when the host's optional-router report — the same /health
// `optional_routers` payload test_degraded_mode_surface.py pins server-side —
// says every router the contribution requires is mounted. When it is not, the
// shell renders the honest "requires package X" state instead of the page.
// This spec exercises the real app (real Vite server, real routing, real
// PackageMountGate), intercepting only the auth and health routes: the mount
// decision must follow the host report, not the deployment behind it.
//
// This is the browser half of the contract; the manifest↔host name contract
// is pinned in Python by test_shell_package_contract.py.
import { expect, test } from "@playwright/test";
import { fileURLToPath } from "node:url";
import type { ViteDevServer } from "vite";

let server: ViteDevServer;
let serverUrl: string;

test.beforeAll(async () => {
  const { createServer } = await import("vite");
  server = await createServer({
    root: fileURLToPath(new URL("..", import.meta.url)),
    server: { host: "127.0.0.1", port: 0 }, // DevSkim: ignore DS162092 until 2027-12-31
  });
  await server.listen();
  serverUrl = server.resolvedUrls!.local[0];
});

test.afterAll(async () => {
  await server?.close();
});

const USER = {
  authenticated: true,
  user: {
    id: "e2e-user",
    username: "e2e",
    role: "admin",
    permissions: [],
    did: null,
    elevated: false,
    elevated_until: null,
  },
};

// Every router the canvas contribution requires, with one unmounted — the
// exact shape /health serves (kind-only public error text, #97 contract).
const PARTIAL_HEALTH = {
  status: "ok",
  degraded: true,
  degraded_services: [],
  optional_routers: {
    "routes.design": "ImportError: router failed to mount; see server logs",
    "routes.canvas": null,
    "routes.evolution": null,
    "routes.rsi": null,
  },
};

const MOUNTED_HEALTH = {
  status: "ok",
  degraded: false,
  degraded_services: [],
  optional_routers: {
    "routes.design": null,
    "routes.canvas": null,
    "routes.evolution": null,
    "routes.rsi": null,
  },
};

test.beforeEach(async ({ page }) => {
  // Registered FIRST: Playwright matches the most recently registered route,
  // so everything the tests stub later overrides this catch-all. It answers
  // the long tail of authenticated-shell probes (capabilities, profile, …)
  // with an empty object: this spec proves the mount gate, not the page's
  // data.
  await page.route("**/v1/**", (r) => r.fulfill({ json: {} }));
  // WorkspaceContext reads a raw list; an object here crashes the provider
  // before any gate renders.
  await page.route("**/v1/workspaces", (r) => r.fulfill({ json: [] }));
  await page.addInitScript(() => localStorage.setItem("hive_onboarded", "1"));
  await page.route("**/v1/setup/status", (r) => r.fulfill({ json: { setup_complete: true } }));
  await page.route("**/v1/auth/whoami", (r) => r.fulfill({ json: USER }));
});

test("an unmounted required router renders the honest requires-package state, not the page", async ({ page }) => {
  await page.route("**/health", (r) => r.fulfill({ json: PARTIAL_HEALTH }));
  // Design Studio's own endpoints must never be hit while the package is
  // unmounted — a page that fetched would be pretending to work.
  const designCalls: string[] = [];
  await page.route("**/v1/design/**", (r) => {
    designCalls.push(r.request().url());
    return r.fulfill({ json: [] });
  });

  await page.goto(new URL("design-studio", serverUrl).href);

  const gate = page.getByTestId("requires-package");
  await expect(gate).toBeVisible();
  await expect(gate).toHaveAttribute("data-package", "canvas");
  await expect(gate.getByRole("heading")).toHaveText("Requires package Canvas & Design Studio");
  await expect(gate).toContainText("routes.design");
  await expect(gate).toContainText("router failed to mount");
  expect(designCalls).toEqual([]);
});

test("the /decks route gates on the same package report", async ({ page }) => {
  await page.route("**/health", (r) => r.fulfill({ json: PARTIAL_HEALTH }));
  await page.goto(new URL("decks", serverUrl).href);
  const gate = page.getByTestId("requires-package");
  await expect(gate).toBeVisible();
  await expect(gate).toHaveAttribute("data-package", "canvas");
});

test("a fully mounted package renders the contributed page, not the gate", async ({ page }) => {
  await page.route("**/health", (r) => r.fulfill({ json: MOUNTED_HEALTH }));
  // Design Studio's own data calls, answered empty so the mounted-page
  // assertion sees the page frame, not a fetch error banner.
  await page.route("**/v1/design/**", (r) => r.fulfill({ json: [] }));
  await page.route("**/v1/design/systems", (r) =>
    r.fulfill({ json: { catalog: { available: true }, systems: [] } }),
  );
  await page.route("**/v1/goals", (r) => r.fulfill({ json: [] }));
  await page.route("**/v1/creative-briefs*", (r) => r.fulfill({ json: [] }));
  await page.route("**/v1/runs*", (r) => r.fulfill({ json: [] }));

  await page.goto(new URL("design-studio", serverUrl).href);

  await expect(page.getByTestId("requires-package")).toHaveCount(0);
  await expect(page.getByLabel("Design Studio", { exact: true })).toBeVisible();
  await expect(page.getByText("Create presentations, posters, infographics, and other visual artifacts")).toBeVisible();
});
