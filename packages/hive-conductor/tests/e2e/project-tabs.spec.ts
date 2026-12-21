/**
 * Canonical Project tabs and working context (#2553).
 *
 * Browser proof over the real stack: the tab strip is fed only by the
 * canonical Project store, a Project deep link resolves against canonical
 * identity or refuses, a rename keeps identity, a deleted Project's link
 * stays dead, rapid switches keep each host honest, and recent-return
 * restore lands back on the last Project under the #1050 contract.
 *
 * Mutations are owner acts (workspaces.write), so this spec runs as the
 * admin the setup wizard provisions; the API helpers create isolated
 * Workspaces per test so workers:1 ordering and reruns cannot collide.
 */

import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { ADMIN_PASS, ADMIN_USER, loginAsAdmin, setupIfNeeded } from "./session";

const FOREIGN_PROJECT_ID = "f0reign00000000000000000000000000";

type WorkspaceRef = { id: string; name: string; rootProjectId: string };

/**
 * Log the admin into an APIRequestContext's own cookie jar. The `request`
 * fixture mints a fresh context that shares nothing with the page (unlike
 * page.request), so anything it calls before this is unauthenticated — the
 * same shape authorization.spec.ts's loginAdminJar documents.
 */
async function loginAdminJar(admin: APIRequestContext): Promise<void> {
  const login = await admin.post("/v1/auth/login", {
    data: { username: ADMIN_USER, password: ADMIN_PASS },
  });
  expect(login.status()).toBe(200);
}

/** Unique per attempt: a retry re-runs the beforeEach, and the workspace
 * strip must never hold two tabs with one name (strict-mode ambiguity). */
function uniqueWorkspaceName(base: string): string {
  return `${base} ${Date.now().toString(36)}`;
}

/** The Projects strip's Root anchor tab, scoped to its own tablist.
 *
 * Unscoped `getByRole("tab", { name: "Root" })` is ambiguous by
 * construction whenever any Workspace tab's name merely CONTAINS "Root"
 * (name matching is substring by default, and the Workspace strip is a
 * sibling tablist on the same toolbar): a strict-mode violation reads as a
 * product failure that isn't one. The tablist scope is the honest locator
 * — and exact:true keeps a future sibling named "Root something" from
 * re-breaking it. */
function rootProjectTab(page: Page) {
  return page
    .getByRole("tablist", { name: "Projects" })
    .getByRole("tab", { name: "Root", exact: true });
}

/**
 * One isolated Workspace per test: canonical store, fresh Root Project.
 *
 * Workspace creation can hit the shared SQLite store's environmental
 * concurrency window (a rare OperationalError 500 when a page-driven read
 * overlaps the write — the same environmental-failure class this suite's
 * retries exist for), so the create gets a bounded retry under a fresh
 * unique name. A deterministic failure still fails on attempt 3.
 */
async function createWorkspace(api: APIRequestContext, baseName: string): Promise<WorkspaceRef> {
  let lastError: Error | null = null;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const name = uniqueWorkspaceName(baseName);
    const created = await api.post("/v1/workspaces", {
      data: { persona_template_id: "pm_fleet", name },
    });
    if (created.status() === 201) {
      const workspace = (await created.json()) as { id: string };
      const root = await api.get(`/v1/workspaces/${workspace.id}/projects/root`);
      expect(root.status()).toBe(200);
      const rootProject = (await root.json()) as { project_id: string };
      return { id: workspace.id, name, rootProjectId: rootProject.project_id };
    }
    lastError = new Error(`POST /v1/workspaces returned ${created.status()}`);
    // Only the environmental 500 is worth a retry; a 401/403/422 is a real
    // failure this helper must surface immediately.
    if (created.status() !== 500) break;
  }
  throw lastError ?? new Error("createWorkspace failed without an answer");
}

async function createProject(
  api: APIRequestContext,
  workspaceId: string,
  parentProjectId: string,
  name: string,
): Promise<{ project_id: string; name: string }> {
  const created = await api.post(`/v1/workspaces/${workspaceId}/projects`, {
    data: { parent_project_id: parentProjectId, name },
  });
  expect(created.status()).toBe(201);
  return (await created.json()) as { project_id: string; name: string };
}

/** Land on Home with THIS test's Workspace active and its Project strip
 * resolved. The strip's Root tab is the Workspace's canonical anchor. */
async function openWorkspaceTabs(page: Page, workspace: WorkspaceRef): Promise<void> {
  await page.goto("/home");
  const switcher = page.getByTestId("workspace-switcher-btn");
  await expect(switcher).toBeVisible({ timeout: 15000 });
  await switcher.click();
  const workspaces = page.getByRole("tablist", { name: "Workspaces" });
  await expect(workspaces).toBeVisible({ timeout: 15000 });
  await workspaces.getByRole("tab", { name: workspace.name, exact: true }).click();
  const projects = page.getByRole("tablist", { name: "Projects" });
  await expect(projects).toBeVisible({ timeout: 15000 });
  await expect(projects.getByRole("tab", { name: "Root" })).toBeVisible({ timeout: 15000 });
}

test.describe("Canonical Project tabs (#2553)", () => {
  test.beforeEach(async ({ page, request }) => {
    // The onboarding tour is a dialog covering the whole app on a fresh
    // browser context (authorization.spec.ts's note): every spec that clicks
    // through the real shell dismisses it before any click can land.
    await page.addInitScript(() => window.localStorage.setItem("hive_onboarded", "1"));
    await setupIfNeeded(page);
    await loginAsAdmin(page);
    // The API jar is separate from the page's: log it in too, so the
    // workspace/project helpers below act as the same admin.
    await loginAdminJar(request);
  });

  test("tabs are canonical: create a generic Project, select it, rename it in place", async ({
    page,
    request,
  }) => {
    const ws = await createWorkspace(request, "Tabs browser");
    await openWorkspaceTabs(page, ws);

    // The anchor tab is the Workspace's Root Project.
    await rootProjectTab(page).click();
    const host = page.getByTestId("project-host");
    await expect(host).toBeVisible({ timeout: 15000 });
    await expect(host).toHaveAttribute("data-project-id", ws.rootProjectId);

    // Create through the strip: generic — a name, no mandatory type.
    await page.getByRole("button", { name: "New project" }).click();
    await page.getByLabel("New project name").fill("Browser Alpha");
    await page.getByRole("button", { name: "Create", exact: true }).click();

    // Selecting the new tab lands on its canonical host with its real id.
    await expect(page.getByRole("tab", { name: "Browser Alpha" })).toBeVisible({
      timeout: 15000,
    });
    await expect(page).toHaveURL(new RegExp(`/w/${ws.id}/p/[a-f0-9]+`));
    const alphaHost = page.getByTestId("project-host");
    await expect(alphaHost).toBeVisible();
    const alphaId = await alphaHost.getAttribute("data-project-id");
    expect(alphaId).toBeTruthy();
    expect(alphaId).not.toBe(ws.rootProjectId);
    await expect(page.getByRole("heading", { name: "Browser Alpha" })).toBeVisible();

    // Rename in place: same id, new name — the tab and the URL survive.
    await page.getByRole("button", { name: "Project actions for Browser Alpha" }).click();
    await page.getByRole("menuitem", { name: "Rename project", exact: true }).click();
    await page.getByLabel("Project name").fill("Browser Alpha Renamed");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Browser Alpha Renamed" })).toBeVisible({
      timeout: 15000,
    });
    await expect(page.getByTestId("project-host")).toHaveAttribute("data-project-id", alphaId!);
    await expect(page.getByRole("tab", { name: "Browser Alpha Renamed" })).toBeVisible();

    // The canonical store says the same thing the browser shows.
    const fetched = await request.get(`/v1/workspaces/${ws.id}/projects/${alphaId}`);
    expect(fetched.status()).toBe(200);
    const fetchedBody = (await fetched.json()) as { name: string; project_id: string };
    expect(fetchedBody.name).toBe("Browser Alpha Renamed");
    expect(fetchedBody.project_id).toBe(alphaId);
  });

  test("a foreign Project id in a deep link refuses and never renders as real", async ({
    page,
    request,
  }) => {
    const ws = await createWorkspace(request, "Tabs foreign");
    await page.goto(`/w/${ws.id}/p/${FOREIGN_PROJECT_ID}`);
    const refusal = page.getByTestId("project-host-refusal");
    await expect(refusal).toBeVisible({ timeout: 15000 });
    await expect(refusal.getByText("Project unavailable")).toBeVisible();
    // No tab activation for an id the canonical tree does not own: the strip
    // shows only canonical Projects, with none selected.
    const rootTab = rootProjectTab(page);
    await expect(rootTab).toBeVisible({ timeout: 15000 });
    await expect(rootTab).not.toHaveAttribute("aria-selected", "true");
    // And the API agrees the id is not this Workspace's: the browser never
    // fabricated content the store refused.
    expect(
      (await request.get(`/v1/workspaces/${ws.id}/projects/${FOREIGN_PROJECT_ID}`)).status(),
    ).toBe(404);
  });

  test("a deleted Project's tab disappears and its deep link stays dead", async ({
    page,
    request,
  }) => {
    const ws = await createWorkspace(request, "Tabs deleted");
    const doomed = await createProject(request, ws.id, ws.rootProjectId, "Doomed");
    await page.goto(`/w/${ws.id}/p/${doomed.project_id}`);
    await expect(page.getByTestId("project-host")).toBeVisible({ timeout: 15000 });

    const deleted = await request.delete(`/v1/workspaces/${ws.id}/projects/${doomed.project_id}`);
    expect(deleted.status()).toBe(204);

    // A reload re-resolves against the canonical store: gone is gone — the
    // host refuses instead of resurrecting client-side state.
    await page.reload();
    await expect(page.getByTestId("project-host-refusal")).toBeVisible({ timeout: 15000 });

    // And the strip no longer offers the deleted Project's tab.
    await openWorkspaceTabs(page, ws);
    await expect(page.getByRole("tab", { name: "Doomed" })).toHaveCount(0);
    await expect(rootProjectTab(page)).toBeVisible();
  });

  test("two Projects in one Workspace switch independently under rapid alternation", async ({
    page,
    request,
  }) => {
    const ws = await createWorkspace(request, "Tabs rapid");
    const alpha = await createProject(request, ws.id, ws.rootProjectId, "Rapid Alpha");
    const beta = await createProject(request, ws.id, ws.rootProjectId, "Rapid Beta");
    await openWorkspaceTabs(page, ws);

    for (let round = 0; round < 3; round += 1) {
      await page.getByRole("tab", { name: "Rapid Alpha" }).click();
      await expect(page.getByTestId("project-host")).toHaveAttribute(
        "data-project-id",
        alpha.project_id,
        { timeout: 15000 },
      );
      await expect(page.getByRole("heading", { name: "Rapid Alpha" })).toBeVisible();
      await page.getByRole("tab", { name: "Rapid Beta" }).click();
      await expect(page.getByTestId("project-host")).toHaveAttribute(
        "data-project-id",
        beta.project_id,
        { timeout: 15000 },
      );
      await expect(page.getByRole("heading", { name: "Rapid Beta" })).toBeVisible();
    }
  });

  test("recent-return restore lands on the last Project (#1050 contract)", async ({
    page,
    request,
  }) => {
    const ws = await createWorkspace(request, "Tabs restore");
    const project = await createProject(request, ws.id, ws.rootProjectId, "Restored");

    // The #1050 contract restores inside the account's own
    // restore-aggressiveness band, so a restore-proof must pin a
    // restore-permitting band as its INPUT, not assume the account state:
    // a long-lived dev stack may carry "off" (its own durable profile
    // choice) from another suite, and "off" correctly means never restore.
    // The prior value goes back in `finally` so the account's other
    // surfaces keep the state they had.
    const prior = await request.get("/v1/profile");
    expect(prior.status()).toBe(200);
    const priorPrefs = ((await prior.json()) as { preferences?: Record<string, unknown> })
      .preferences ?? {};
    const priorRestore = priorPrefs["workspace_restore_aggressiveness"];
    const setRestore = async (value: string): Promise<void> => {
      const patched = await request.patch("/v1/profile", {
        data: { field: "workspace_restore_aggressiveness", value },
      });
      expect(patched.status()).toBe(200);
    };
    try {
      await setRestore("balanced");

      // Visit the Project for real: the shell's own LastSurfaceTracker stamps
      // the deep-link path into `hive_last_surface` — the exact write the
      // restore decision later reads. Hand-stamping the blob here would race
      // the live tracker's own pagehide write and test the fixture, not the
      // product. Same `hive_last_surface` blob Home restore already uses —
      // no second preference store.
      await page.goto(`/w/${ws.id}/p/${project.project_id}`);
      await expect(page.getByTestId("project-host")).toHaveAttribute(
        "data-project-id",
        project.project_id,
        { timeout: 15000 },
      );

      // Fresh arrival on /: the #1050 decision restores the recorded Project
      // path, and the host resolves it against the canonical store.
      await page.goto("/");
      await expect(page).toHaveURL(new RegExp(`/w/${ws.id}/p/${project.project_id}`), {
        timeout: 15000,
      });
      await expect(page.getByTestId("project-host")).toHaveAttribute(
        "data-project-id",
        project.project_id,
        { timeout: 15000 },
      );
      await expect(page.getByRole("heading", { name: "Restored" })).toBeVisible();
    } finally {
      await setRestore(typeof priorRestore === "string" ? priorRestore : "balanced");
    }
  });
});
