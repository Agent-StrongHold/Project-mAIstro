/**
 * Navigation coverage (#1417, reworked by #2862): every permanent primary-nav
 * destination is reachable from the supported navigation without typing its
 * URL, and every URL-only destination renders at its route while staying out
 * of the navigation. The route/entry-point inventory this spec enforces is
 * `packages/hive-conductor/docs/route-inventory.md`.
 *
 * #2862 / ADR-120326-b51e decision 1: primary navigation is Project-first.
 * The permanent rail carries Home and the account utilities (Credentials,
 * Settings) — the surfaces that pass the issue's "nearly every user needs
 * this" test. Every subsystem destination (Chat, Goals, Attention,
 * Approvals, Design Studio, DAG Builder, DAG Runs, Schedules, Missions,
 * Backlog, Capabilities, Quotas, Inner Temple, RSI, Containers, CLI, Audit)
 * holds NO permanent nav row: its contextual entry is the module's widget
 * inside a Project composition (`components/ProjectComposition.tsx`) or on
 * Home, and its deep-link route stays registered until its #2274 retirement
 * row burns (decision 7: migration is inventory-first, deletion-last — no
 * route purge). The URL-only walks below pin both halves: the route still
 * serves its surface, and the rail never advertises it.
 *
 * Each permanent row must exist in BOTH chrome modes (desktop icon rail,
 * narrow-screen drawer), be reachable by keyboard, land on its destination,
 * and leave exactly one active entry bearing its accessible name. A
 * URL-only destination must leave NO active rail entry — nothing in the
 * chrome may claim a surface the nav does not carry.
 *
 * Reachability is per principal, matching AppShell's capabilities-driven nav
 * filter (#373): the scoped URL-only surfaces (Schedules, Containers, RSI)
 * are walked under the admin account, which `principal_has_permission`
 * passes through every gate; the daily user (granted only `dags.write`)
 * asserts their absence from both chrome modes.
 */

import { expect, test, type BrowserContext, type Locator, type Page } from "@playwright/test";
import { ADMIN_PASS, ADMIN_USER, loginAsAdmin, loginAsPM, setupIfNeeded } from "./session";

test.describe.configure({ mode: "serial" });

let context: BrowserContext;
let narrowContext: BrowserContext;
let page: Page;
let narrowPage: Page;
let adminContext: BrowserContext;
let adminNarrowContext: BrowserContext;
let adminPage: Page;
let adminNarrowPage: Page;

/** One row per permanent `fullNav` entry in AppShell.tsx (#2862: Home plus
 * the account utilities). A label that disappears from the shell fails the
 * visibility step; a destination that fails to render fails the probe; an
 * ambiguous active state fails the single-active check. No permanent row
 * carries an authorization gate anymore: the scoped surfaces are URL-only
 * (see URL_ONLY_SCOPED_ENTRIES), so their gating lives at the surface, not
 * in the chrome (#373's contract now enforced by authorization.spec.ts). */
const NAV_ENTRIES: Array<{ label: string; path: string; probe: (p: Page) => Locator }> = [
  // #1048 / #2274: Home is the default landing; legacy Dashboard deleted.
  { label: "Home", path: "/home", probe: (p) => p.getByRole("heading", { name: "Home", exact: true }) },
  // Account utilities (#58/#1050): the scope-correct surface for credential
  // router scope and account settings sits outside any one Project.
  { label: "Credentials", path: "/credentials", probe: (p) => p.getByRole("heading", { name: "Integration credentials", exact: true }) },
  { label: "Settings", path: "/settings", probe: (p) => p.getByRole("heading", { name: "Settings", exact: true }) },
];

/** Surfaces that keep their deep-link route but hold NO primary nav row
 * (#2862 / decision 1). Their contextual entry is the module's composition
 * widget inside a Project or on Home; the route survives until its #2274
 * retirement row burns. Each must still render its surface (walked under
 * the daily user) and never appear in the rail. */
const URL_ONLY_ENTRIES: Array<{ path: string; navLabel: string; probe: (p: Page) => Locator }> = [
  { path: "/memory", navLabel: "Memory", probe: (p) => p.getByRole("heading", { name: "Memory", exact: true }) },
  { path: "/chat", navLabel: "Chat", probe: (p) => p.getByLabel("Chat messages") },
  // #65: the Goal-centric inspection surface; its contextual entry is the
  // goal-list/goal-card widget (goals-navigation.spec.ts owns the surface's
  // own deep-link behavior).
  { path: "/goals", navLabel: "Goals", probe: (p) => p.getByRole("heading", { name: "Goals", exact: true }) },
  { path: "/attention", navLabel: "Attention", probe: (p) => p.getByRole("heading", { name: "Attention", exact: true }) },
  { path: "/approvals", navLabel: "Approvals", probe: (p) => p.getByRole("heading", { name: "Approvals", exact: true }) },
  { path: "/design-studio", navLabel: "Design Studio", probe: (p) => p.getByRole("heading", { name: "Design Studio", exact: true }) },
  { path: "/dags", navLabel: "DAG Builder", probe: (p) => p.getByRole("heading", { name: "DAG Builder", exact: true }) },
  { path: "/dag-runs", navLabel: "DAG Runs", probe: (p) => p.getByRole("heading", { name: "Runs", exact: true }) },
  { path: "/backlog", navLabel: "Backlog", probe: (p) => p.getByRole("heading", { name: "Backlog", exact: true }) },
  { path: "/capabilities", navLabel: "Capabilities", probe: (p) => p.getByRole("heading", { name: "Capabilities", exact: true }) },
  { path: "/quotas", navLabel: "Quotas", probe: (p) => p.getByRole("heading", { name: "Quotas & Stats", exact: true }) },
  { path: "/cli", navLabel: "CLI", probe: (p) => p.getByRole("heading", { name: "CLI", exact: true }) },
  { path: "/audit", navLabel: "Audit", probe: (p) => p.getByRole("heading", { name: "Audit Log", exact: true }) },
];

/** The URL-only surfaces whose page itself is authorization-gated
 * (`schedules.write`, `containers.control`, `rsi.execute` — #373/#1417):
 * the daily user gets the safe boundary instead of the page, so the render
 * half is walked under the admin account. The rail-absence half applies to
 * every principal and is asserted in both chrome modes below. */
const URL_ONLY_SCOPED_ENTRIES: Array<{ path: string; navLabel: string; probe: (p: Page) => Locator }> = [
  { path: "/schedules", navLabel: "Schedules", probe: (p) => p.getByRole("heading", { name: "Schedules", exact: true }) },
  { path: "/containers", navLabel: "Containers", probe: (p) => p.getByRole("heading", { name: "Containers", exact: true }) },
  { path: "/rsi", navLabel: "RSI", probe: (p) => p.getByRole("heading", { name: "RSI — Recursive Self-Improvement", exact: true }) },
];

/** #2273: deleted capability pages — deep links redirect to Capabilities and
 * must not revive Agents/MCP/Skills/Topology modules (Evolution-style). */
const CAPABILITY_RETIREMENT_REDIRECTS: Array<{ path: string; navLabel: string }> = [
  { path: "/agents", navLabel: "Agents" },
  { path: "/mcp", navLabel: "Integrations" },
  { path: "/skills", navLabel: "Skills" },
  { path: "/topology", navLabel: "Topology" },
];

/** What the setup wizard's daily user is granted: routes/setup.py's
 * `_DEFAULT_DAILY_USER_PERMISSIONS` is `["dags.write"]`. #2862: no permanent
 * nav row carries a scope gate anymore, so the daily-user walk covers every
 * permanent row. */
const DAILY_USER_ENTRIES = NAV_ENTRIES;

/** CI's 20s per-test budget splits the daily user's nav rows into chunks. */
function chunk<T>(items: T[], size: number): T[][] {
  const out: T[][] = [];
  for (let i = 0; i < items.length; i += size) out.push(items.slice(i, i + size));
  return out;
}

async function expectSingleActiveRailEntry(p: Page, label: string): Promise<void> {
  const active = p.locator(".icon-sidebar .nav-icon.active");
  await expect(active).toHaveCount(1);
  await expect(active).toHaveAccessibleName(label);
}

async function expectNoActiveRailEntry(p: Page): Promise<void> {
  // A URL-only destination must leave the rail with no active entry: the
  // chrome may not claim a surface the nav does not carry.
  await expect(p.locator(".icon-sidebar .nav-icon.active")).toHaveCount(0);
}

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
    viewport: { width: 1440, height: 900 },
  });
  // Same onboarding skip the other authenticated specs seed: the modal would
  // otherwise sit over the chrome under test, and force-clicking past it is
  // exactly what these selectors must not need.
  await context.addInitScript(() => {
    window.localStorage.setItem("hive_onboarded", "1");
  });
  page = await context.newPage();
  await setupIfNeeded(page);
  await loginAsPM(page);

  // A second, narrow session for the drawer: drawer chrome replaces the rail
  // below 900px, and its login cookie is per-context.
  narrowContext = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
    viewport: { width: 640, height: 900 },
  });
  await narrowContext.addInitScript(() => {
    window.localStorage.setItem("hive_onboarded", "1");
  });
  narrowPage = await narrowContext.newPage();
  await setupIfNeeded(narrowPage);
  await loginAsPM(narrowPage);

  // Admin sessions for the scoped URL-only surfaces: `principal_has_permission`
  // (middleware/auth.py) passes an admin through every gate, so their pages
  // (not just their boundaries) render for this principal.
  adminContext = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
    viewport: { width: 1440, height: 900 },
  });
  await adminContext.addInitScript(() => {
    window.localStorage.setItem("hive_onboarded", "1");
  });
  adminPage = await adminContext.newPage();
  await setupIfNeeded(adminPage);
  await loginAsAdmin(adminPage);

  adminNarrowContext = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
    viewport: { width: 640, height: 900 },
  });
  await adminNarrowContext.addInitScript(() => {
    window.localStorage.setItem("hive_onboarded", "1");
  });
  adminNarrowPage = await adminNarrowContext.newPage();
  await setupIfNeeded(adminNarrowPage);
  await loginAsAdmin(adminNarrowPage);
});

test.afterAll(async () => {
  await context.close();
  await narrowContext.close();
  await adminContext.close();
  await adminNarrowContext.close();
});

const RAIL_CHUNK_SIZE = 7;
const DRAWER_CHUNK_SIZE = 7;

for (const [index, group] of chunk(DAILY_USER_ENTRIES, RAIL_CHUNK_SIZE).entries()) {
  test(`desktop icon rail reaches destinations ${index + 1}/${chunk(DAILY_USER_ENTRIES, RAIL_CHUNK_SIZE).length} by keyboard (${group[0].label} → ${group[group.length - 1].label})`, async () => {
    await page.goto("/home");
    for (const entry of group) {
      // Scoped to the rail: the drawer renders the same labels and is
      // display:none here — a page-level name query would resolve two links
      // and violate strict mode. The rail is visible from every destination,
      // so the chunk chains from wherever the previous row landed instead of
      // paying a full SPA reload per entry inside CI's 20s budget.
      const link = page.locator(".icon-sidebar").getByRole("link", { name: entry.label, exact: true });
      await expect(link).toBeVisible();
      // Keyboard activation, not click: the entry must be operable without a
      // pointer, per the acceptance criteria.
      await link.focus();
      await page.keyboard.press("Enter");
      await page.waitForURL(`**${entry.path}`);
      await expect(entry.probe(page)).toBeVisible();
      await expectSingleActiveRailEntry(page, entry.label);
    }
  });
}

for (const [index, group] of chunk(DAILY_USER_ENTRIES, DRAWER_CHUNK_SIZE).entries()) {
  test(`narrow-screen drawer reaches destinations ${index + 1}/${chunk(DAILY_USER_ENTRIES, DRAWER_CHUNK_SIZE).length} by keyboard and dismisses (${group[0].label} → ${group[group.length - 1].label})`, async () => {
    await narrowPage.goto("/home");
    for (const entry of group) {
      const hamburger = narrowPage.getByRole("button", { name: "Open menu" });
      await expect(hamburger).toBeVisible();
      await hamburger.focus();
      await narrowPage.keyboard.press("Enter");
      // `nav.drawer`, not `.drawer`: Chat renders its own sessions `aside`
      // with class `drawer`, which would collide in strict mode.
      const drawerLink = narrowPage.locator("nav.drawer").getByRole("link", { name: entry.label, exact: true });
      await expect(drawerLink).toBeVisible();
      await drawerLink.focus();
      await narrowPage.keyboard.press("Enter");
      await narrowPage.waitForURL(`**${entry.path}`);
      // The drawer must close itself after choosing a destination — the
      // content underneath is otherwise unreachable on a 640px screen.
      await expect(narrowPage.locator(".drawer.open")).toHaveCount(0);
      await expect(entry.probe(narrowPage)).toBeVisible();
    }
  });
}

/** The permission half of the contract (route-inventory.md), restated for
 * #2862's URL-only chrome: the daily user holds no
 * `schedules.write`/`containers.control`/`rsi.execute` grant, and none of
 * the retired permanent subsystem destinations may appear in EITHER chrome
 * mode for this account — their contextual entries are composition widgets,
 * not rail rows. The reset first arranges the no-grant state this test
 * asserts from, whatever an earlier spec (authorization.spec.ts grants and
 * revokes `rsi.execute` on the same store-persistent account) left behind. */
test("retired subsystem destinations stay out of both chrome modes for every principal", async ({ request }) => {
  const login = await request.post("/v1/auth/login", {
    data: { username: ADMIN_USER, password: ADMIN_PASS },
  });
  expect(login.status()).toBe(200);
  const who = await page.request.get("/v1/auth/whoami");
  expect(who.status()).toBe(200);
  const { user } = await who.json();
  expect(user, "daily-user page must have a session before the reset").toBeTruthy();
  const granted = await request.patch(`/v1/auth/users/${user.id}/permissions`, {
    data: { permissions: ["dags.write"] },
  });
  expect(granted.status()).toBe(200);
  // A reload is the no-stale-cache contract doing its job: the next snapshot
  // is a fresh, no-store fetch that reflects the reset immediately.
  await page.reload();
  await narrowPage.reload();

  const retired = URL_ONLY_ENTRIES.map((e) => e.navLabel).concat(URL_ONLY_SCOPED_ENTRIES.map((e) => e.navLabel));
  // #1048: Home is the default landing; the union restarts from the new
  // landing after the reload above.
  await page.goto("/home");
  const rail = page.locator(".icon-sidebar");
  for (const label of retired) {
    await expect(rail.getByRole("link", { name: label, exact: true })).toHaveCount(0);
  }
  const hamburger = narrowPage.getByRole("button", { name: "Open menu" });
  await expect(hamburger).toBeVisible();
  await hamburger.focus();
  await narrowPage.keyboard.press("Enter");
  for (const label of retired) {
    await expect(narrowPage.locator("nav.drawer").getByRole("link", { name: label, exact: true })).toHaveCount(0);
  }
  // Dismiss via the drawer's own close control so the assertion above ran
  // against a genuinely open drawer and the session is left clean.
  await narrowPage.getByRole("button", { name: "Close menu" }).click();
  await expect(narrowPage.locator(".drawer.open")).toHaveCount(0);
});

for (const [index, group] of chunk(URL_ONLY_ENTRIES, 7).entries()) {
  test(`URL-only destinations render and stay out of the navigation ${index + 1}/${chunk(URL_ONLY_ENTRIES, 7).length} (${group[0].navLabel} → ${group[group.length - 1].navLabel})`, async () => {
    const rail = page.locator(".icon-sidebar");
    for (const entry of group) {
      // Not deleted: the route still serves its surface while its #2274
      // retirement row is pending (decision 7 — deletion-last).
      await page.goto(entry.path);
      await expect(entry.probe(page)).toBeVisible();
      await expectNoActiveRailEntry(page);
      await expect(rail.getByRole("link", { name: entry.navLabel, exact: true })).toHaveCount(0);
    }
  });
}

for (const entry of URL_ONLY_SCOPED_ENTRIES) {
  test(`scoped URL-only destination ${entry.navLabel} renders for the granted principal and stays out of the navigation`, async () => {
    // The page (not just its boundary) renders for the admin, but the rail
    // still carries no entry — for any principal.
    await adminPage.goto(entry.path);
    await expect(entry.probe(adminPage)).toBeVisible();
    await expectNoActiveRailEntry(adminPage);
    await expect(
      adminPage.locator(".icon-sidebar").getByRole("link", { name: entry.navLabel, exact: true }),
    ).toHaveCount(0);
  });
}

test("legacy /messages /optimizer /optimization-inbox redirect to Attention without reviving modules", async () => {
  // #1049 MERGE: deleted MessageBoard + OptimizationInbox must not render.
  for (const path of ["/messages", "/optimizer", "/optimization-inbox"] as const) {
    await page.goto(path);
    await page.waitForURL("**/attention");
    await expect(page.getByRole("heading", { name: "Attention", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Message Board", exact: true })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Optimization Inbox", exact: true })).toHaveCount(0);
    // #2862: Attention is URL-only, so no rail entry claims it.
    await expectNoActiveRailEntry(page);
    await expect(page.locator(".icon-sidebar").getByRole("link", { name: "Messages", exact: true })).toHaveCount(0);
    await expect(page.locator(".icon-sidebar").getByRole("link", { name: "Optimizer", exact: true })).toHaveCount(0);
  }
});

test("/cli/canvas keeps its compatibility redirect onto Design Studio", async () => {
  // Preserved contract (#95), asserted here alongside
  // design-studio-truthfulness.spec.ts so the nav-coverage inventory carries
  // the redirect's URL-only half: the destination renders, the rail claims
  // nothing (#2862 — Design Studio is not a permanent destination).
  await page.goto("/cli/canvas");
  await page.waitForURL("**/design-studio");
  await expect(page.getByRole("heading", { name: "Design Studio", exact: true })).toBeVisible();
  await expectNoActiveRailEntry(page);
});

test("browser back and forward return canonical surfaces after rail navigation", async () => {
  // Settings, not Attention: the back/forward invariant is about history and
  // active state, and its rail row must be a permanent destination (#2862
  // retired the subsystem rows from the chrome).
  await page.goto("/home");
  const link = page.locator(".icon-sidebar").getByRole("link", { name: "Settings", exact: true });
  await link.click();
  await page.waitForURL("**/settings");
  await expect(page.getByRole("heading", { name: "Settings", exact: true })).toBeVisible();

  await page.goBack();
  await page.waitForURL("**/home");
  await expect(page.getByRole("heading", { name: "Home", exact: true })).toBeVisible();
  await expectSingleActiveRailEntry(page, "Home");

  await page.goForward();
  await page.waitForURL("**/settings");
  await expect(page.getByRole("heading", { name: "Settings", exact: true })).toBeVisible();
  await expectSingleActiveRailEntry(page, "Settings");
});

test("retired capability URLs redirect to Capabilities without reviving legacy modules (#2273)", async () => {
  const rail = page.locator(".icon-sidebar");
  for (const entry of CAPABILITY_RETIREMENT_REDIRECTS) {
    await page.goto(entry.path);
    await page.waitForURL("**/capabilities");
    await expect(page.getByRole("heading", { name: "Capabilities", exact: true })).toBeVisible();
    // Legacy headings must not appear — that would mean the deleted page
    // module was revived (same failure mode as Evolution for #2275).
    await expect(page.getByRole("heading", { name: "The Hive", exact: true })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "MCP", exact: true })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Skills", exact: true })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Topology", exact: true })).toHaveCount(0);
    // #2862: Capabilities is URL-only, so no rail entry claims it.
    await expectNoActiveRailEntry(page);
    await expect(rail.getByRole("link", { name: entry.navLabel, exact: true })).toHaveCount(0);
  }
});

test("retired /missions and /work-items redirect to Backlog without reviving deleted modules (#2274)", async () => {
  const rail = page.locator(".icon-sidebar");
  for (const entry of [
    { path: "/missions", navLabel: "Missions" },
    { path: "/work-items", navLabel: "Work Items" },
  ] as const) {
    await page.goto(entry.path);
    await page.waitForURL("**/backlog");
    await expect(page.getByRole("heading", { name: "Backlog", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Missions", exact: true })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Jira drafts", exact: true })).toHaveCount(0);
    await expectNoActiveRailEntry(page);
    await expect(rail.getByRole("link", { name: entry.navLabel, exact: true })).toHaveCount(0);
  }
});

test("retired /knowledge redirects to Profile without reviving Inner Temple (#2274)", async () => {
  await page.goto("/knowledge");
  await page.waitForURL("**/profile");
  await expect(page.getByTestId("workspace-default-landing")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Inner Temple", exact: true })).toHaveCount(0);
  await expectNoActiveRailEntry(page);
  await expect(
    page.locator(".icon-sidebar").getByRole("link", { name: "Inner Temple", exact: true }),
  ).toHaveCount(0);
});

test("Evolution is hidden for v1.0 — no nav entry and no shipped surface (#2275)", async () => {
  // Hide, not URL-only: the route is unregistered so /evolution must not
  // present Evolution Engine. Restore is v1.2 / #51 only.
  await page.goto("/evolution");
  // Absence means nothing while AppShellSkeleton is up (#2275 review):
  // goto returns at `load`, before AuthGuard's setup/whoami round trips
  // answer, so a count-0 taken then latches before the router renders
  // anything. Wait out the skeleton itself — only it carries aria-busy,
  // and it is removed exactly when the session round trips have answered
  // and the resolved route (shell or empty fall-through) has rendered.
  await expect(page.locator(".app-shell[aria-busy='true']")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Evolution Engine", exact: true })).toHaveCount(0);
  await expect(
    page.locator(".icon-sidebar").getByRole("link", { name: "Evolution", exact: true }),
  ).toHaveCount(0);
});
