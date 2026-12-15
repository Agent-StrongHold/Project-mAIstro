/**
 * Astra worksurface chrome (PR #2859) — the shell-level geometry the
 * adaptation promises, asserted as computed style and live DOM against the
 * real app and its canonical backend, so a regression in the chrome layer
 * fails here instead of surfacing in a design review.
 *
 * Scope is chrome only: the worksurface container, the persistent composer,
 * the keyboard focus ring, card geometry, the serif display register and the
 * responsive Home project matrix. Widget behavior, pinning semantics, the
 * composition runtime and the dock's conversation contract are pinned by
 * their own specs (composition-runtime.spec.ts, workspace-agent-dock.spec.ts,
 * workspace-home-shell.spec.ts) — none of that is re-asserted here.
 *
 * Home's matrix assertions read the workspace the session actually owns
 * (setup wizard provisions it on a cold boot): real canonical state, real
 * durable layout, no stubs and no seeded fixtures. The matrix is
 * presentation, so what is asserted is the grid, never any particular
 * region content.
 */
import { expect, test } from "@playwright/test";
import { loginAsPM, setupIfNeeded } from "./session";

test.beforeEach(async ({ page }) => {
  await setupIfNeeded(page);
  await loginAsPM(page);
});

test.describe("Astra worksurface chrome (PR #2859)", () => {
  test("the worksurface content column centres at the 1440px container over the field bloom", async ({
    page,
  }) => {
    await page.goto("/chat", { waitUntil: "domcontentloaded" });
    const main = page.locator(".main-content");
    await expect(main).toBeVisible({ timeout: 15000 });
    // The reference's container: main { max-width: 1440px; margin: auto }.
    await expect(main).toHaveCSS("max-width", "1440px");
    await expect(main).toHaveCSS("margin-left", "auto");
    await expect(main).toHaveCSS("margin-right", "auto");
    // The field: one ellipse bloom anchored at the top-left corner over the
    // field colour (accent-mixed, so it is a gradient — not a flat colour).
    const fieldImage = await page.locator(".app-shell").evaluate(
      (el) => getComputedStyle(el).backgroundImage,
    );
    expect(fieldImage).toContain("radial-gradient(ellipse");
  });

  test("the persistent Workshop Agent composer is a sticky bottom bar with the keyboard contract intact", async ({
    page,
  }) => {
    await page.goto("/goals", { waitUntil: "domcontentloaded" });
    const dock = page.locator(".agent-dock");
    await expect(dock).toBeVisible({ timeout: 15000 });
    // The reference composer: sticky at the worksurface column's floor.
    await expect(dock).toHaveCSS("position", "sticky");
    await expect(dock).toHaveCSS("bottom", "0px");
    // Collapsed, the launcher bar IS the composer affordance — present
    // without any per-page wiring (the #2549 contract).
    const launcher = page.getByTestId("workspace-agent-launcher");
    await expect(launcher).toBeVisible();
    // Opening is honest (aria-expanded names a rendered panel), Escape
    // closes, and focus returns to the launcher — the dock's pinned
    // keyboard journey.
    await launcher.click();
    const panel = page.getByTestId("workspace-agent-dock");
    await expect(panel).toBeVisible();
    await expect(launcher).toHaveAttribute("aria-expanded", "true");
    await page.keyboard.press("Escape");
    await expect(panel).not.toBeVisible();
    await expect(launcher).toBeFocused();
  });

  test("keyboard focus wears the ochre Astra ring (3px, offset 2px)", async ({ page }) => {
    await page.goto("/chat", { waitUntil: "domcontentloaded" });
    await page.locator(".main-content").waitFor({ state: "visible", timeout: 15000 });
    // The first Tab lands keyboard focus on the skip link — read the ring
    // the browser actually computed for it.
    await page.keyboard.press("Tab");
    const ring = await page.evaluate(() => {
      const el = document.activeElement;
      if (!el) return null;
      const cs = getComputedStyle(el);
      return {
        tag: el.tagName,
        width: cs.outlineWidth,
        style: cs.outlineStyle,
        color: cs.outlineColor,
        offset: cs.outlineOffset,
      };
    });
    expect(ring).not.toBeNull();
    expect(ring?.tag).toBe("A");
    expect(ring?.width).toBe("3px");
    expect(ring?.style).toBe("solid");
    expect(ring?.offset).toBe("2px");
    // #ab692f in the light scheme the harness runs.
    expect(ring?.color).toBe("rgb(171, 105, 47)");
  });

  test("cards take the Astra panel geometry (radius 20, long soft shadow)", async ({ page }) => {
    await page.goto("/chat", { waitUntil: "domcontentloaded" });
    const card = page.locator(".card").first();
    await expect(card).toBeVisible({ timeout: 15000 });
    await expect(card).toHaveCSS("border-radius", "20px");
    await expect(card).toHaveCSS("box-shadow", /6px 22px/);
  });

  test("page titles use the serif Astra display register", async ({ page }) => {
    await page.goto("/home", { waitUntil: "domcontentloaded" });
    const h1 = page.locator(".page-header h1");
    await expect(h1).toBeVisible({ timeout: 15000 });
    await expect(h1).toHaveCSS("font-family", /Georgia/);
  });

  test("Home renders the responsive project matrix: two columns, one on phones", async ({ page }) => {
    await page.goto("/home", { waitUntil: "domcontentloaded" });
    // Real canonical state: the workspace the session owns, its durable
    // layout, its projections — no stubs. The matrix is presentation, so
    // the assertion is on the grid, not on any particular region content.
    const grid = page.getByTestId("home-regions");
    await expect(grid).toBeVisible({ timeout: 15000 });
    await expect(grid).toHaveClass(/composition-grid--matrix/);
    // Desktop tier (the reference's .pair): 1fr 1fr.
    await page.setViewportSize({ width: 1280, height: 900 });
    const wide = await grid.evaluate(
      (el) => getComputedStyle(el).gridTemplateColumns.split(" ").length,
    );
    expect(wide).toBe(2);
    // Phone tier (the reference's ≤620px tier, at the app's 640px floor):
    // one column. The cascade itself decides — the media query is the
    // contract under test.
    await page.setViewportSize({ width: 600, height: 800 });
    const narrow = await grid.evaluate(
      (el) => getComputedStyle(el).gridTemplateColumns.split(" ").length,
    );
    expect(narrow).toBe(1);
    // And back: the matrix is ephemeral presentation, not state.
    await page.setViewportSize({ width: 1280, height: 900 });
    const wideAgain = await grid.evaluate(
      (el) => getComputedStyle(el).gridTemplateColumns.split(" ").length,
    );
    expect(wideAgain).toBe(2);
  });
});
