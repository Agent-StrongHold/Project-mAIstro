/**
 * Navigation coverage (#1417): every retained shipped surface is reachable
 * from the supported navigation without typing its URL, and every alias or
 * redirect resolves to its canonical surface with exactly one active nav
 * entry. The route/entry-point inventory this spec enforces is
 * `docs/route-inventory.md`.
 *
 * Deliberately not a link-count assertion: the inventory is the contract,
 * and a count alone would pass while hiding an orphaned or mislabeled
 * destination. Each row must exist in BOTH chrome modes (desktop icon rail,
 * narrow-screen drawer), be reachable by keyboard, land on its destination,
 * and leave exactly one active entry bearing its accessible name.
 *
 * Reachability is per principal, matching AppShell's capabilities-driven nav
 * filter (#373): the entries carrying an authorization gate (`schedules.write`,
 * `containers.control`, and since #373 RSI's `rsi.execute` surface) are
 * asserted absent for the setup wizard's daily user (granted only
 * `dags.write`) and walked under the admin account, which
 * `principal_has_permission` passes through every gate.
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

/** One row per `fullNav` entry in AppShell.tsx. A label that disappears from
 * the shell fails the visibility step; a destination that fails to render
 * fails the probe; an ambiguous active state fails the single-active check.
 *
 * `scope` marks the entries AppShell renders conditionally: the value is the
 * API-enforced permission that gate reads (`scope` for the mutation gates,
 * and since #373 the RSI surface's `rsi.execute` — same policy table, same
 * `/v1/auth/capabilities` contract), so the entry is only expected for a
 * principal holding the grant — the setup wizard's admin (every permission)
 * and not the daily user (see DAILY_USER_ENTRIES below). */
const NAV_ENTRIES: Array<{ label: string; path: string; scope?: string; probe: (p: Page) => Locator }> = [
  // #1048 / #2274: Home is the default landing; legacy Dashboard deleted.
  { label: "Home", path: "/home", probe: (p) => p.getByRole("heading", { name: "Home", exact: true }) },
  { label: "Chat", path: "/chat", probe: (p) => p.getByLabel("Chat messages") },
  // #65: the Goal-centric inspection surface. Its reachability is asserted
  // here like every other shipped destination; goals-navigation.spec.ts owns
  // the surface's own deep-link behavior so this row stays a chrome check.
  { label: "Goals", path: "/goals", probe: (p) => p.getByRole("heading", { name: "Goals", exact: true }) },
  // Concept step 7: the read-only combined Goals | To-do | Decide surface.
  { label: "Do", path: "/do", probe: (p) => p.getByRole("heading", { name: "Do", exact: true }) },
  { label: "Attention", path: "/attention", probe: (p) => p.getByRole("heading", { name: "Attention", exact: true }) },
  { label: "Approvals", path: "/approvals", probe: (p) => p.getByRole("heading", { name: "Approvals", exact: true }) },
  { label: "Design Studio", path: "/design-studio", probe: (p) => p.getByRole("heading", { name: "Design Studio", exact: true }) },
  { label: "DAG Builder", path: "/dags", probe: (p) => p.getByRole("heading", { name: "DAG Builder", exact: true }) },
  { label: "DAG Runs", path: "/dag-runs", probe: (p) => p.getByRole("heading", { name: "Runs", exact: true }) },
  { label: "Schedules", path: "/schedules", scope: "schedules.write", probe: (p) => p.getByRole("heading", { name: "Schedules", exact: true }) },
  { label: "Missions", path: "/missions", probe: (p) => p.getByRole("heading", { name: "Missions", exact: true }) },
  { label: "Backlog", path: "/backlog", probe: (p) => p.getByRole("heading", { name: "Backlog", exact: true }) },
  { label: "Capabilities", path: "/capabilities", probe: (p) => p.getByRole("heading", { name: "Capabilities", exact: true }) },
  // #1049 MERGE: Optimizer + Messages removed from nav; URLs redirect to Attention.
  { label: "Quotas", path: "/quotas", probe: (p) => p.getByRole("heading", { name: "Quotas & Stats", exact: true }) },
  { label: "Inner Temple", path: "/knowledge", probe: (p) => p.getByRole("heading", { name: "Inner Temple", exact: true }) },
  // #373: RSI is a gated surface — without an effective-or-elevatable
  // `rsi.execute` the entry is hidden entirely, with the entry carrying a
  // locked marker when the grant only needs self-elevation. Either state
  // changes the accessible name away from the plain "RSI" the walk matches,
  // so like the other gated rows it is asserted absent for the daily user
  // and walked under the admin account.
  { label: "RSI", path: "/rsi", scope: "rsi.execute", probe: (p) => p.getByRole("heading", { name: "RSI — Recursive Self-Improvement", exact: true }) },
  { label: "Containers", path: "/containers", scope: "containers.control", probe: (p) => p.getByRole("heading", { name: "Containers", exact: true }) },
  { label: "CLI", path: "/cli", probe: (p) => p.getByRole("heading", { name: "CLI", exact: true }) },
  { label: "Credentials", path: "/credentials", probe: (p) => p.getByRole("heading", { name: "Integration credentials", exact: true }) },
  { label: "Audit", path: "/audit", probe: (p) => p.getByRole("heading", { name: "Audit Log", exact: true }) },
  { label: "Settings", path: "/settings", probe: (p) => p.getByRole("heading", { name: "Settings", exact: true }) },
];

/** Legacy rows the cutover plan replaces or hides (docs/route-inventory.md):
 * they must keep rendering at their URL while staying out of the nav. */
const URL_ONLY_ENTRIES: Array<{ path: string; heading: string; navLabel: string }> = [
  { path: "/work-items", heading: "Jira drafts", navLabel: "Work Items" },
  { path: "/memory", heading: "Memory", navLabel: "Memory" },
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
 * `_DEFAULT_DAILY_USER_PERMISSIONS` is `["dags.write"]`, and AppShell's
 * capabilities-driven filter hides any gated entry whose permission the
 * session cannot act on or elevate to (#1417 review; #373 moved the whole
 * filter onto the live capability snapshot). The ordinary-principal walk
 * below covers exactly these rows; the gated rows are asserted absent for
 * this account and walked under the admin account instead. */
const DAILY_USER_ENTRIES = NAV_ENTRIES.filter((entry) => !entry.scope);

/** CI's 20s per-test budget, not caution, splits the daily user's nav rows
 * into chunks (#1049 removed Messages + Optimizer from the rail). */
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

  // Admin sessions for the two scope-bearing rows: `principal_has_permission`
  // (middleware/auth.py) passes an admin through every gate, so `visibleNav`
  // shows them all — this is the principal for whom Schedules and Containers
  // are meant to appear.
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

/** The permission half of the contract (route-inventory.md): the daily user
 * holds no `schedules.write`/`containers.control`/`rsi.execute` grant, so
 * AppShell must not render those entries in EITHER chrome mode — the pages'
 * every mutation would 403 for this account. Hidden, not merely unlinked
 * from the rail. The reset first arranges the no-grant state this test
 * asserts from, whatever an earlier spec (authorization.spec.ts grants and
 * revokes `rsi.execute` on the same store-persistent account) left behind;
 * authorization.spec.ts pins the same discipline. */
test("mutation-scoped destinations stay out of both chrome modes without the grant", async ({ request }) => {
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

  const scoped = NAV_ENTRIES.filter((entry) => entry.scope);
  await expect(page.locator(".icon-sidebar").getByRole("link", { name: "RSI", exact: true })).toHaveCount(0);
  // #1048: Home is the default landing; the union keeps #373's RSI absence
  // check at the reloaded page above and restarts from the new landing.
  await page.goto("/home");
  for (const entry of scoped) {
    await expect(page.locator(".icon-sidebar").getByRole("link", { name: entry.label, exact: true })).toHaveCount(0);
  }
  const hamburger = narrowPage.getByRole("button", { name: "Open menu" });
  await expect(hamburger).toBeVisible();
  await hamburger.focus();
  await narrowPage.keyboard.press("Enter");
  for (const entry of scoped) {
    await expect(narrowPage.locator("nav.drawer").getByRole("link", { name: entry.label, exact: true })).toHaveCount(0);
  }
  // Dismiss via the drawer's own close control so the assertion above ran
  // against a genuinely open drawer and the session is left clean.
  await narrowPage.getByRole("button", { name: "Close menu" }).click();
  await expect(narrowPage.locator(".drawer.open")).toHaveCount(0);
});

for (const scopedGroup of chunk(NAV_ENTRIES.filter((entry) => entry.scope), 7)) {
  test(`admin icon rail reaches the grant-gated destinations by keyboard (${scopedGroup.map((e) => e.label).join(", ")})`, async () => {
    await adminPage.goto("/home");
    for (const entry of scopedGroup) {
      const link = adminPage.locator(".icon-sidebar").getByRole("link", { name: entry.label, exact: true });
      await expect(link).toBeVisible();
      await link.focus();
      await adminPage.keyboard.press("Enter");
      await adminPage.waitForURL(`**${entry.path}`);
      await expect(entry.probe(adminPage)).toBeVisible();
      await expectSingleActiveRailEntry(adminPage, entry.label);
    }
  });

  test(`admin drawer reaches the grant-gated destinations by keyboard and dismisses (${scopedGroup.map((e) => e.label).join(", ")})`, async () => {
    await adminNarrowPage.goto("/home");
    for (const entry of scopedGroup) {
      const hamburger = adminNarrowPage.getByRole("button", { name: "Open menu" });
      await expect(hamburger).toBeVisible();
      await hamburger.focus();
      await adminNarrowPage.keyboard.press("Enter");
      const drawerLink = adminNarrowPage.locator("nav.drawer").getByRole("link", { name: entry.label, exact: true });
      await expect(drawerLink).toBeVisible();
      await drawerLink.focus();
      await adminNarrowPage.keyboard.press("Enter");
      await adminNarrowPage.waitForURL(`**${entry.path}`);
      await expect(adminNarrowPage.locator(".drawer.open")).toHaveCount(0);
      await expect(entry.probe(adminNarrowPage)).toBeVisible();
    }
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
    await expectSingleActiveRailEntry(page, "Attention");
    await expect(page.locator(".icon-sidebar").getByRole("link", { name: "Messages", exact: true })).toHaveCount(0);
    await expect(page.locator(".icon-sidebar").getByRole("link", { name: "Optimizer", exact: true })).toHaveCount(0);
  }
});

test("/cli/canvas keeps its compatibility redirect onto Design Studio", async () => {
  // Preserved contract (#95), asserted here alongside
  // design-studio-truthfulness.spec.ts so the nav-coverage inventory carries
  // the redirect's active-state half too.
  await page.goto("/cli/canvas");
  await page.waitForURL("**/design-studio");
  await expect(page.getByRole("heading", { name: "Design Studio", exact: true })).toBeVisible();
  await expectSingleActiveRailEntry(page, "Design Studio");
});

test("browser back and forward return canonical surfaces after rail navigation", async () => {
  // Attention, not Schedules: the back/forward invariant is about history and
  // active state, and the daily-user session driving it may not hold
  // `schedules.write` (the scoped rows are walked under the admin account).
  await page.goto("/home");
  const link = page.locator(".icon-sidebar").getByRole("link", { name: "Attention", exact: true });
  await link.click();
  await page.waitForURL("**/attention");
  await expect(page.getByRole("heading", { name: "Attention", exact: true })).toBeVisible();

  await page.goBack();
  await page.waitForURL("**/home");
  await expect(page.getByRole("heading", { name: "Home", exact: true })).toBeVisible();
  await expectSingleActiveRailEntry(page, "Home");

  await page.goForward();
  await page.waitForURL("**/attention");
  await expect(page.getByRole("heading", { name: "Attention", exact: true })).toBeVisible();
  await expectSingleActiveRailEntry(page, "Attention");
});

test("URL-only legacy rows still render but stay out of the navigation", async () => {
  for (const entry of URL_ONLY_ENTRIES) {
    // Not deleted: the route still serves its surface while its replacement
    // is owned by the cutover issues.
    await page.goto(entry.path);
    await expect(page.getByRole("heading", { name: entry.heading, exact: true })).toBeVisible();
  }
  const rail = page.locator(".icon-sidebar");
  for (const entry of URL_ONLY_ENTRIES) {
    await expect(rail.getByRole("link", { name: entry.navLabel, exact: true })).toHaveCount(0);
  }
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
    await expectSingleActiveRailEntry(page, "Capabilities");
    await expect(rail.getByRole("link", { name: entry.navLabel, exact: true })).toHaveCount(0);
  }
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
