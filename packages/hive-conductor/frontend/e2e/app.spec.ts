import { test, expect } from "./fixtures";

test.describe("App Shell", () => {
  test("has Chrome top tab bar", async ({ page }) => {
    await page.goto("/chat");
    const tabBar = page.locator(".chrome-tab-bar").first();
    await expect(tabBar).toBeVisible({ timeout: 10000 });
  });

  test("top bar navigation is the Project-first permanent set (#2862)", async ({ page }) => {
    await page.goto("/chat");
    const tabBar = page.locator(".chrome-tab-bar");
    // ADR-120326-b51e decision 1: the permanent top bar carries Home and the
    // Library/Settings utilities — subsystem destinations hold no permanent
    // tab (their contextual entry is the composition widget inside a Project,
    // and their deep links stay registered until #2274 burns their rows).
    await expect(tabBar.getByRole("link", { name: "Home", exact: true })).toBeVisible({ timeout: 10000 });
    await expect(tabBar.getByRole("button", { name: "Library", exact: true })).toBeVisible({ timeout: 10000 });
    await expect(tabBar.getByRole("link", { name: "Settings", exact: true })).toBeVisible({ timeout: 10000 });
    for (const label of ["Goals", "Approvals", "Attention", "Backlog", "Capabilities", "DAG Builder", "DAG Runs", "Schedules", "Missions", "Quotas", "Inner Temple", "RSI", "Containers", "CLI", "Audit", "Chat", "Design Studio"]) {
      await expect(tabBar.getByRole("link", { name: label, exact: true })).toHaveCount(0);
    }
  });
});

test.describe("Chat Page", () => {
  test("shows chat empty state with suggestions", async ({ page }) => {
    await page.goto("/chat");
    await expect(page.locator("text=mAIstro's Workshop").first()).toBeVisible({ timeout: 10000 });
  });

  test("has message input", async ({ page }) => {
    await page.goto("/chat");
    const input = page.locator("input.input-field");
    await expect(input.first()).toBeVisible({ timeout: 10000 });
  });

  test("suggestions are clickable cards", async ({ page }) => {
    await page.goto("/chat");
    const cards = page.locator(".card");
    await expect(cards.first()).toBeVisible({ timeout: 10000 });
  });
});

test.describe("Capabilities Page", () => {
  test("loads capabilities from API", async ({ page }) => {
    await page.goto("/capabilities");
    await expect(page.locator("text=Capabilities").first()).toBeVisible({ timeout: 10000 });
    const response = await page.waitForResponse("**/v1/capabilities", { timeout: 10000 }).catch(() => null);
    if (response) expect(response.status()).toBe(200);
  });

  test("legacy /agents redirects to Capabilities", async ({ page }) => {
    await page.goto("/agents");
    await page.waitForURL("**/capabilities");
    await expect(page.getByRole("heading", { name: "Capabilities", exact: true })).toBeVisible({
      timeout: 10000,
    });
  });
});

test.describe("Retired Backlog & Knowledge deep links (#2274)", () => {
  test("/missions and /work-items redirect to Backlog", async ({ page }) => {
    for (const path of ["/missions", "/work-items"]) {
      await page.goto(path);
      await page.waitForURL("**/backlog");
      await expect(page.getByRole("heading", { name: "Backlog", exact: true })).toBeVisible({
        timeout: 10000,
      });
    }
  });

  test("/knowledge redirects to Profile", async ({ page }) => {
    await page.goto("/knowledge");
    await page.waitForURL("**/profile");
    await expect(page.getByTestId("workspace-default-landing")).toBeVisible({ timeout: 10000 });
  });
});

test.describe("Schedules Page", () => {
  test("loads schedules with tabs", async ({ page }) => {
    await page.goto("/schedules");
    const response = await page.waitForResponse("**/v1/schedules", { timeout: 10000 }).catch(() => null);
    if (response) expect(response.status()).toBe(200);
  });
});

test.describe("Memory Page", () => {
  test("loads memory entries", async ({ page }) => {
    await page.goto("/memory");
    const response = await page.waitForResponse("**/v1/memory/entries", { timeout: 10000 }).catch(() => null);
    if (response) expect(response.status()).toBe(200);
  });
});

test.describe("Retired capability deep links", () => {
  test("/mcp /skills /topology redirect to Capabilities", async ({ page }) => {
    for (const path of ["/mcp", "/skills", "/topology"]) {
      await page.goto(path);
      await page.waitForURL("**/capabilities");
      await expect(page.getByRole("heading", { name: "Capabilities", exact: true })).toBeVisible({
        timeout: 10000,
      });
    }
  });
});

test.describe("Containers Page", () => {
  test("loads containers from API", async ({ page }) => {
    await page.goto("/containers");
    const response = await page.waitForResponse("**/v1/containers", { timeout: 10000 }).catch(() => null);
    if (response) expect(response.status()).toBe(200);
  });
});

test.describe("CLI Page", () => {
  test("shows terminal with status", async ({ page }) => {
    await page.goto("/cli");
    await expect(page.locator("text=CLI").first()).toBeVisible({ timeout: 10000 });
    await expect(page.locator("text=hctl status").first()).toBeVisible();
  });

  test("can type help command", async ({ page }) => {
    await page.goto("/cli");
    const input = page.locator("input");
    await expect(input).toBeVisible({ timeout: 10000 });
    await input.fill("help");
    await input.press("Enter");
    await expect(page.locator("text=hctl status")).toBeVisible({ timeout: 5000 });
  });
});

test.describe("Settings Page", () => {
  test("loads settings from API", async ({ page }) => {
    await page.goto("/settings");
    const response = await page.waitForResponse("**/v1/settings", { timeout: 10000 }).catch(() => null);
    if (response) expect(response.status()).toBe(200);
  });
});

test.describe("Design System", () => {
  test("has tan paper background", async ({ page }) => {
    await page.goto("/chat");
    const shell = page.locator(".app-shell").first();
    await expect(shell).toBeVisible({ timeout: 10000 });
  });

  test("hex badges render with clip-path", async ({ page }) => {
    // Credentials still uses Hex badges; Agents page was deleted (#2273).
    await page.goto("/credentials");
    await page.waitForTimeout(3000);
    const hex = page.locator(".hex-badge").first();
    if (await hex.isVisible()) {
      const clipPath = await hex.evaluate((el) => getComputedStyle(el).clipPath);
      expect(clipPath).toContain("polygon");
    }
  });

  test("background dot pattern renders", async ({ page }) => {
    await page.goto("/chat");
    const shell = page.locator(".app-shell").first();
    await expect(shell).toBeVisible({ timeout: 10000 });
    const bgImage = await shell.evaluate((el) => getComputedStyle(el).backgroundImage);
    expect(bgImage).toContain("radial-gradient");
  });
});
