/**
 * Capabilities shell (#2273): primary nav lands on the unified surface over
 * `/v1/capabilities`; legacy Agents/MCP/Skills/Topology pages are deleted and
 * their URLs redirect here without reviving those modules.
 */
import { expect, test } from "@playwright/test";
import { loginAsAdmin, loginAsPM, setupIfNeeded } from "./session";

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    window.localStorage.setItem("hive_onboarded", "1");
  });
  await setupIfNeeded(page);
  await loginAsPM(page);
});

test("Capabilities deep link loads the API surface (#2862: no permanent nav row)", async ({ page }) => {
  // #2862 / ADR-120326-b51e decision 1: Capabilities holds no permanent rail
  // entry; the deep link is the URL-only entry until its #2274 row burns.
  await page.goto("/capabilities");
  await expect(page.getByRole("heading", { name: "Capabilities", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Re-discover providers" })).toBeVisible();
});

test("Capabilities happy path: list slots and re-discover over the public API", async ({ page }) => {
  // POST /v1/capabilities/discover requires config.write (authorization.py).
  // loginAsPM only seeds dags.write; admin holds config.write without elevation
  // (same pattern as settings / credentials / workspace-lifecycle e2e).
  // beforeEach logged this context in as PM, and App.tsx's AuthGuard renders
  // the authenticated shell for ANY path once a session cookie exists (there
  // is no /login route) -- so the PM cookie must go before admin can reach
  // the login form, which otherwise never mounts.
  await page.context().clearCookies();
  await loginAsAdmin(page);

  const listPromise = page.waitForResponse(
    (r) => r.url().includes("/v1/capabilities") && !r.url().includes("discover") && r.request().method() === "GET",
    { timeout: 15000 },
  );
  await page.goto("/capabilities");
  const listRes = await listPromise;
  expect(listRes.status()).toBe(200);
  await expect(page.getByRole("heading", { name: "Capabilities", exact: true })).toBeVisible();

  const discoverPromise = page.waitForResponse(
    (r) => r.url().includes("/v1/capabilities/discover") && r.request().method() === "POST",
    { timeout: 15000 },
  );
  await page.getByRole("button", { name: "Re-discover providers" }).click();
  const discoverRes = await discoverPromise;
  expect(discoverRes.ok()).toBeTruthy();
  await expect(page.getByRole("heading", { name: "Capabilities", exact: true })).toBeVisible();
});

test("Agents, Integrations, Skills, and Topology stay out of primary nav", async ({ page }) => {
  await page.goto("/capabilities");
  const topBar = page.locator(".chrome-tab-bar");
  await expect(topBar.getByRole("link", { name: "Agents", exact: true })).toHaveCount(0);
  await expect(topBar.getByRole("link", { name: "Integrations", exact: true })).toHaveCount(0);
  await expect(topBar.getByRole("link", { name: "Skills", exact: true })).toHaveCount(0);
  await expect(topBar.getByRole("link", { name: "Topology", exact: true })).toHaveCount(0);
  // #2862: Capabilities itself is URL-only too — the whole subsystem row
  // family stays out of the chrome.
  await expect(topBar.getByRole("link", { name: "Capabilities", exact: true })).toHaveCount(0);
});

test("legacy capability URLs redirect to Capabilities and do not revive deleted modules", async ({
  page,
}) => {
  for (const path of ["/agents", "/mcp", "/skills", "/topology"]) {
    await page.goto(path);
    await page.waitForURL("**/capabilities");
    await expect(page.getByRole("heading", { name: "Capabilities", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "The Hive", exact: true })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "MCP", exact: true })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Skills", exact: true })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Topology", exact: true })).toHaveCount(0);
  }
});
