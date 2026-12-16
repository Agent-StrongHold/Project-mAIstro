// Project composition (#2554/#2862) — the composition runtime applied at
// Project scope inside the canonical Project host (#2553).
//
// Like composition-runtime.spec.ts, these intercepted tests prove the
// *wiring*, not the backend authorization (that lives in
// test_project_composition_routes.py): every response is registered below,
// no backend or real credentials are used. What they pin — ADR-120326-b51e
// decision 1's contextual Project hosts, reached at the host deep link:
//
// - the Project host renders its durable composition through the SAME shared
//   renderer Home uses (instances, honest denied/unknown-module states,
//   canonical widget-data reads at Project scope);
// - the granular controls (add / pin / configure / remove) speak the
//   Project composition endpoints — never Home's — and carry the revision;
// - a refused write says so and re-syncs, never a silent overwrite.
import { expect, test, type Page, type Route } from "@playwright/test";

const WS = "ws-comp";
const PROJECT = "proj-alpha";
const VIEW_ID = "view-default";
const VIEWS_PATH = `**/v1/workspaces/${WS}/projects/${PROJECT}/composition/views`;
const COMPOSITION_PATH = `**/v1/workspaces/${WS}/projects/${PROJECT}/composition/views/${VIEW_ID}`;
const WIDGET_PATH = (id: string) =>
  `**/v1/workspaces/${WS}/projects/${PROJECT}/composition/views/${VIEW_ID}/widget-data/${id}`;
const HOST_URL = `/w/${WS}/p/${PROJECT}`;

const workspace = {
  id: WS,
  name: "Composition runtime",
  persona_template_id: "personal",
  active: true,
  members: [{ user_id: "daily", role: "owner" }],
  checklist: [],
  theme_id: "default",
  tool_bindings: [],
};

type Region = Record<string, unknown>;

function region(id: string, extra: Region = {}): Region {
  return {
    id,
    kind: "goals",
    pinned: false,
    position: 0,
    size: "1",
    resource_type: "none",
    resource_id: null,
    reason: null,
    module: null,
    module_version: null,
    representation: null,
    config: {},
    ...extra,
  };
}

const PROJECT_ROW = {
  project_id: PROJECT,
  workspace_id: WS,
  name: "Launch the workshop",
  parent_project_id: "proj-root",
  is_root: false,
  created_at: "2026-12-01T09:00:00Z",
};

const ROOT_ROW = {
  project_id: "proj-root",
  workspace_id: WS,
  name: "Root",
  parent_project_id: null,
  is_root: true,
};

/** The stored composition under test: one bound goal card (answers), one
 * bound goal card (denied — missing or beyond the boundary), one unbound
 * note, and one instance naming a module this build does not host. */
const BASE_REGIONS: Region[] = [
  region("pj-goal-ok", {
    kind: "goals",
    position: 0,
    resource_type: "goal",
    resource_id: "goal-1",
    module: "goal-card",
    module_version: "1.0.0",
    representation: "compact",
    config: { show_runs: true },
  }),
  region("pj-goal-denied", {
    kind: "goals",
    position: 1,
    resource_type: "goal",
    resource_id: "goal-2",
    module: "goal-card",
    module_version: "1.0.0",
    representation: "compact",
    config: { show_runs: false },
  }),
  region("pj-note", {
    kind: "note",
    position: 2,
    module: "note",
    module_version: "1.0.0",
    representation: "compact",
    config: { text: "context note" },
  }),
  region("pj-from-the-future", {
    kind: "goals",
    position: 3,
    module: "future-widget",
    module_version: "9.0.0",
    representation: "compact",
    config: {},
  }),
];

function viewsListing() {
  return {
    ok: true,
    workspace_id: WS,
    project_id: PROJECT,
    owner_scope: "personal",
    revision: 7,
    updatedAt: "2026-12-03T12:00:00Z",
    baseline: {
      revision: 0,
      updatedAt: null,
      adoptedRevision: 0,
      hasNewerBaseline: false,
    },
    views: [
      {
        view_id: VIEW_ID,
        workspace_id: WS,
        project_id: PROJECT,
        owner_scope: "personal",
        title: "Overview",
        order: 0,
        hidden: false,
        layout_revision: 7,
        updated_at: "2026-12-03T12:00:00Z",
        created_at: "2026-12-03T12:00:00Z",
      },
    ],
  };
}

function composition(regions: Region[] = BASE_REGIONS) {
  return {
    view: viewsListing().views[0],
    workspace_id: WS,
    project_id: PROJECT,
    view_id: VIEW_ID,
    title: "Overview",
    revision: 7,
    updatedAt: "2026-12-03T12:00:00Z",
    regions,
    modules: [],
    preferences: {},
  };
}

async function mockShell(page: Page) {
  await page.addInitScript(() => localStorage.setItem("hive_onboarded", "1"));
  await page.addInitScript(
    ([ws]) => localStorage.setItem("hive_active_workspace_id", ws as string),
    [WS],
  );
  // Keep unrelated shell reads inert; every response relevant to the
  // Project composition is registered more specifically below.
  await page.route("**/v1/**", (route) => route.fulfill({ json: [] }));
  // The Project tab strip reads the tree at shell level with a shape guard;
  // the inert catch-all answers every shape-violating `[]`, so the strip's
  // two reads get real shapes here (registered after the catch-all).
  await page.route(`**/v1/workspaces/${WS}/projects/root`, (route) =>
    route.fulfill({ json: ROOT_ROW }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/proj-root/children`, (route) =>
    route.fulfill({ json: [PROJECT_ROW] }),
  );
  // The host's own resolution: the (workspace, project) pair against the
  // canonical store, its ancestry and its children.
  await page.route(`**/v1/workspaces/${WS}/projects/${PROJECT}`, (route) =>
    route.fulfill({ json: PROJECT_ROW }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/${PROJECT}/children`, (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/${PROJECT}/lineage`, (route) =>
    route.fulfill({ json: [ROOT_ROW, PROJECT_ROW] }),
  );
  await page.route("**/health", (route) => route.fulfill({ json: { status: "ok" } }));
  await page.route("**/v1/setup/status", (route) =>
    route.fulfill({ json: { setup_complete: true } }),
  );
  await page.route("**/v1/auth/whoami", (route) =>
    route.fulfill({
      json: {
        authenticated: true,
        user: { id: "daily", username: "daily", role: "user", permissions: [] },
      },
    }),
  );
  await page.route("**/v1/workspaces", (route) => route.fulfill({ json: [workspace] }));
}

async function mockComposition(page: Page, body: unknown) {
  await page.route(VIEWS_PATH, (route) => route.fulfill({ json: viewsListing() }));
  await page.route(COMPOSITION_PATH, (route) => route.fulfill({ json: body }));
}

/** The named canonical reads behind bound instances: goal-1 answers, goal-2
 * is denied (missing or not visible — deliberately indistinguishable). */
async function mockWidgetData(page: Page, calls: string[] = []) {
  const answer = (status: string, data: unknown, reason: string | null = null) => ({
    instance_id: "",
    workspace_id: WS,
    project_id: PROJECT,
    resource_type: "goal",
    resource_id: "",
    status,
    reason,
    data,
  });
  await page.route(WIDGET_PATH("pj-goal-ok"), (route) => {
    calls.push(route.request().url());
    return route.fulfill({ json: { ...answer("ok", { goal_id: "goal-1" }), instance_id: "pj-goal-ok" } });
  });
  await page.route(WIDGET_PATH("pj-goal-denied"), (route) => {
    calls.push(route.request().url());
    return route.fulfill({
      json: {
        ...answer("denied", null, "missing or not visible to this caller"),
        instance_id: "pj-goal-denied",
        resource_id: "goal-2",
      },
    });
  });
}

async function assertHostRendered(page: Page) {
  await expect(page.getByTestId("project-host")).toBeVisible();
  await expect(page.getByTestId("project-composition")).toBeVisible();
}

test("the Project host renders its composition through the shared runtime", async ({ page }) => {
  const widgetDataCalls: string[] = [];
  await mockShell(page);
  await mockComposition(page, composition());
  await mockWidgetData(page, widgetDataCalls);

  await page.goto(HOST_URL);
  await assertHostRendered(page);

  // The host resolved the canonical pair before rendering anything.
  await expect(page.getByRole("heading", { name: "Launch the workshop", exact: true })).toBeVisible();

  // The shared renderer hosts the instances — the same component Home uses,
  // now at Project scope (ADR-120326-b51e decision 1's contextual hosts).
  const ids = await page.getByTestId("composition-instance").evaluateAll((els) =>
    els.map((el) => (el as HTMLElement).dataset.instanceId),
  );
  expect(ids).toEqual(["pj-goal-ok", "pj-goal-denied", "pj-note", "pj-from-the-future"]);

  // The bound card reads its canonical resource through the named read.
  await expect(
    page.locator("[data-instance-id='pj-goal-ok']").getByTestId("widget-ok"),
  ).toContainText("goal · goal-1");

  // The denied binding says so honestly, with the backend's reason.
  await expect(
    page.locator("[data-instance-id='pj-goal-denied']").getByTestId("widget-denied"),
  ).toContainText("missing or not visible to this caller");

  // A module this build does not host renders the honest unavailable state.
  await expect(page.getByTestId("widget-unknown-module")).toContainText("future-widget");

  // Bound reads went to the PROJECT's widget-data door, not Home's.
  for (const url of widgetDataCalls) {
    expect(url).toContain(
      `/workspaces/${WS}/projects/${PROJECT}/composition/views/${VIEW_ID}/widget-data/`,
    );
  }
});

test("the durable controls speak the Project composition endpoints, revision-checked", async ({
  page,
}) => {
  const calls: { path: string; method: string; body: Record<string, unknown> | null }[] = [];
  await mockShell(page);
  await mockWidgetData(page);

  let current = composition();
  let revision = 7;

  async function track(route: Route) {
    const req = route.request();
    const url = new URL(req.url());
    calls.push({
      path: url.pathname + url.search,
      method: req.method(),
      body: req.method() === "DELETE" ? null : req.postDataJSON(),
    });
    return route;
  }

  await page.route(VIEWS_PATH, (route) => route.fulfill({ json: viewsListing() }));
  await page.route(COMPOSITION_PATH, (route) => track(route).then((r) => r.fulfill({ json: current })));

  // Add: the page posts the chosen module revision-checked to the PROJECT's
  // regions door — never Home's — and the durable answer is what renders.
  const withGoalsList: Region[] = [
    ...BASE_REGIONS,
    region("pj-goal-list", {
      kind: "goals",
      position: 4,
      module: "goal-list",
      module_version: "1.0.0",
      representation: "compact",
      config: { limit: 6, only_active: false },
    }),
  ];
  await page.route(
    `**/v1/workspaces/${WS}/projects/${PROJECT}/composition/views/${VIEW_ID}/regions`,
    async (route) => {
      await track(route);
      current = { ...current, revision: 8, regions: withGoalsList };
      revision = 8;
      return route.fulfill({ json: { ok: true, ...current } });
    },
  );

  // Pin: presentation only — the same wire contract Home speaks.
  await page.route(
    `**/v1/workspaces/${WS}/projects/${PROJECT}/composition/views/${VIEW_ID}/regions/pj-goal-ok/pin`,
    async (route) => {
      await track(route);
      current = {
        ...current,
        revision: 9,
        regions: current.regions.map((r) => (r.id === "pj-goal-ok" ? { ...r, pinned: true } : r)),
      };
      revision = 9;
      return route.fulfill({ json: { ok: true, revision, regions: current.regions, region: { id: "pj-goal-ok", pinned: true } } });
    },
  );

  // Configure: the note's closed schema field goes out verbatim.
  const configured: Region[] = withGoalsList.map((r) =>
    r.id === "pj-note" ? { ...r, config: { text: "composed inside the project" } } : r,
  );
  await page.route(
    `**/v1/workspaces/${WS}/projects/${PROJECT}/composition/views/${VIEW_ID}/regions/pj-note/configure`,
    async (route) => {
      await track(route);
      current = { ...current, revision: 10, regions: configured };
      revision = 10;
      return route.fulfill({ json: { ok: true, ...current } });
    },
  );

  // Remove: the bound canonical resource is untouched; the revision rides
  // the query string like Home's DELETE.
  const removed: Region[] = configured.filter((r) => r.id !== "pj-from-the-future");
  await page.route(
    `**/v1/workspaces/${WS}/projects/${PROJECT}/composition/views/${VIEW_ID}/regions/pj-from-the-future?*`,
    async (route) => {
      await track(route);
      current = { ...current, revision: 11, regions: removed };
      revision = 11;
      return route.fulfill({ json: { ok: true, ...current } });
    },
  );

  await page.goto(HOST_URL);
  await assertHostRendered(page);

  // Add a Goals list widget.
  await page.getByTestId("project-add-widget").click();
  await page.getByRole("menuitem", { name: "Goals", exact: true }).click();
  await expect(page.locator("[data-instance-id='pj-goal-list']")).toBeVisible();

  // Pin (Lock in worksurface mode) the answering goal card.
  await page
    .locator("[data-instance-id='pj-goal-ok']")
    .getByRole("button", { name: "Lock Goal" })
    .click();
  await expect(
    page.locator("[data-instance-id='pj-goal-ok']").getByRole("button", { name: "Unlock Goal" }),
  ).toBeVisible();

  // Configure the note through its closed schema.
  await page.locator("[data-instance-id='pj-note']").getByRole("button", { name: /^More actions for / }).click();
  await page.getByRole("menuitem", { name: "Configure", exact: true }).click();
  await page.locator("[data-instance-id='pj-note']").getByLabel("Note text").fill("composed inside the project");
  await page.locator("[data-instance-id='pj-note']").getByRole("button", { name: "Save" }).click();
  await expect(page.locator("[data-instance-id='pj-note']").getByLabel("Note text")).toHaveCount(0);

  // Remove the unhostable future instance.
  await page
    .locator("[data-instance-id='pj-from-the-future']")
    .getByRole("button", { name: /^More actions for / })
    .click();
  await page.getByRole("menuitem", { name: "Remove", exact: true }).click();
  await expect(page.locator("[data-instance-id='pj-from-the-future']")).toHaveCount(0);

  // Every write went to the PROJECT composition door, each carrying the
  // revision the page held when the control fired.
  const writes = calls.filter((c) => c.method !== "GET");
  expect(writes.length).toBe(4);
  for (const write of writes) {
    expect(write.path).toContain(`/workspaces/${WS}/projects/${PROJECT}/composition`);
    expect(write.path).not.toContain("/home/");
  }
  expect(writes[0].body).toMatchObject({ module: "goal-list", expectedRevision: 7 });
  expect(writes[1].body).toMatchObject({ pinned: true, expectedRevision: 8 });
  expect(writes[2].body).toMatchObject({ config: { text: "composed inside the project" }, expectedRevision: 9 });
  expect(writes[3].method).toBe("DELETE");
  expect(writes[3].path).toContain("expectedRevision=10");
});

test("a refused Project write says so and re-syncs, never a silent overwrite", async ({ page }) => {
  await mockShell(page);
  await mockWidgetData(page);
  await page.route(VIEWS_PATH, (route) => route.fulfill({ json: viewsListing() }));
  await page.route(COMPOSITION_PATH, (route) => route.fulfill({ json: composition() }));
  await page.route(
    `**/v1/workspaces/${WS}/projects/${PROJECT}/composition/views/${VIEW_ID}/regions`,
    (route) =>
      route.fulfill({
        status: 409,
        json: {
          detail: {
            message: "the layout changed since you loaded it",
            revision: 9,
            regions: [],
          },
        },
      }),
  );

  await page.goto(HOST_URL);
  await assertHostRendered(page);

  await page.getByTestId("project-add-widget").click();
  await page.getByRole("menuitem", { name: "Note", exact: true }).click();

  // The stale revision conflict opens the explicit recovery modal comparing
  // the server revision against the proposed edit, never silently overwriting.
  const modal = page.getByTestId("worksurface-conflict-modal");
  await expect(modal).toBeVisible();
  await expect(modal).toContainText("Current server layout (rev 9)");
  await modal.getByRole("button", { name: "Adopt current layout" }).click();
  await expect(modal).toHaveCount(0);
});
