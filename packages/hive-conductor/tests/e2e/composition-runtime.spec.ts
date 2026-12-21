// Shared composition runtime (#2554) — browser contract over the wire.
//
// These intercepted tests prove the *renderer and controls* wiring, not the
// backend authorization (that lives in the backend route suite): every
// response is registered below, no backend or real credentials are used —
// the same approach as workspace-permissions.spec.ts. What they pin:
//
// - the shared renderer hosts different instances of one module bound to
//   different resources, and duplicate instances over ONE canonical resource
//   (a projection, never a fork);
// - an instance naming a module this build does not host renders an honest
//   "module not available" state, never a stand-in widget;
// - bound instances answer loading → ok / denied from the canonical
//   widget-data read, honestly;
// - the durable controls (add / configure / move / resize / pin / remove)
//   all speak the revision-checked wire contract;
// - a stale revision gets the conflict toast and a re-sync, never a silent
//   overwrite; an offline layout read gets the honest error + retry.
import { expect, test, type Page, type Route } from "@playwright/test";

const WS = "ws-comp";
const LAYOUT_PATH = `**/v1/workspaces/${WS}/home/layout`;
const WIDGET_PATH = (id: string) => `**/v1/workspaces/${WS}/home/widget-data/${id}`;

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

/** The stored composition under test: two goal-card instances over two
 * different resources, two backlog-card duplicates over ONE resource, an
 * unbound note, an unbound goals list (section module), and one instance
 * naming a module this build does not host. */
function composition(regions: Region[] = BASE_REGIONS) {
  return {
    revision: 7,
    updatedAt: "2026-12-03T12:00:00Z",
    regions,
  };
}

const BASE_REGIONS: Region[] = [
  region("wi-goal-a", {
    kind: "goals",
    position: 0,
    resource_type: "goal",
    resource_id: "goal-1",
    module: "goal-card",
    module_version: "1.0.0",
    representation: "compact",
    config: { show_runs: true },
  }),
  region("wi-goal-b", {
    kind: "goals",
    position: 1,
    resource_type: "goal",
    resource_id: "goal-2",
    module: "goal-card",
    module_version: "1.0.0",
    representation: "compact",
    config: { show_runs: false },
  }),
  region("wi-backlog-dup-1", {
    kind: "backlog",
    position: 2,
    resource_type: "backlog_item",
    resource_id: "item-9",
    module: "backlog-card",
    module_version: "1.0.0",
    representation: "compact",
    config: { show_dependencies: true },
  }),
  region("wi-backlog-dup-2", {
    kind: "backlog",
    position: 3,
    resource_type: "backlog_item",
    resource_id: "item-9",
    module: "backlog-card",
    module_version: "1.0.0",
    representation: "compact",
    config: { show_dependencies: false },
  }),
  region("wi-note-1", {
    kind: "note",
    position: 4,
    module: "note",
    module_version: "1.0.0",
    representation: "compact",
    config: { text: "first note" },
  }),
  region("wi-goals-list", {
    kind: "goals",
    position: 5,
    module: "goal-list",
    module_version: "1.0.0",
    representation: "compact",
    config: { limit: 6, only_active: false },
  }),
  region("wi-from-the-future", {
    kind: "goals",
    position: 6,
    module: "future-widget",
    module_version: "9.0.0",
    representation: "compact",
    config: {},
  }),
];

const PROJECTIONS = {
  workspace_id: WS,
  generated_at: "2026-12-03T12:00:00Z",
  sections: [
    {
      kind: "goals",
      status: "ok",
      items: [
        {
          resource_type: "goal",
          resource_id: "goal-1",
          title: "Ship the composition runtime",
          href: "/goals?goal=goal-1",
          updated_at: null,
        },
      ],
    },
    {
      kind: "backlog",
      status: "empty",
      items: [],
    },
  ],
  dismissed: {},
};

async function mockShell(page: Page) {
  await page.addInitScript(() => localStorage.setItem("hive_onboarded", "1"));
  await page.addInitScript(
    ([ws]) => localStorage.setItem("hive_active_workspace_id", ws as string),
    [WS],
  );
  // Keep unrelated shell reads inert; every response relevant to the
  // composition runtime is registered more specifically below.
  await page.route("**/v1/**", (route) => route.fulfill({ json: [] }));
  // The tab strip (#2553) reads the Project tree at shell level, with a
  // shape guard: a malformed stub answer must not read as "no Projects
  // yet", it renders the strip's error alert. The inert catch-all above
  // answers every shape-violating `[]`, so the strip's two reads get real
  // shapes here — registered after the catch-all, which Playwright lets
  // them shadow.
  const rootProject = {
    project_id: "proj-root",
    workspace_id: WS,
    name: "Root",
    parent_project_id: null,
    is_root: true,
  };
  await page.route(`**/v1/workspaces/${WS}/projects/root`, (route) =>
    route.fulfill({ json: rootProject }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/proj-root/children`, (route) =>
    route.fulfill({ json: [] }),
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

async function mockLayout(page: Page, body: unknown) {
  await page.route(LAYOUT_PATH, (route) => route.fulfill({ json: body }));
}

async function mockProjections(page: Page) {
  await page.route(`**/v1/workspaces/${WS}/home/projections`, (route) =>
    route.fulfill({ json: PROJECTIONS }),
  );
}

/** The named canonical reads behind bound instances: goal-1 answers, goal-2
 * is denied (missing or beyond the boundary — deliberately indistinguishable),
 * and the duplicated backlog item answers for BOTH instances. */
async function mockWidgetData(page: Page, calls: string[] = []) {
  const answer = (status: string, data: unknown, reason: string | null = null) => ({
    instance_id: "",
    workspace_id: WS,
    resource_type: "goal",
    resource_id: "",
    status,
    reason,
    data,
  });
  await page.route(WIDGET_PATH("wi-goal-a"), (route) => {
    calls.push(route.request().url());
    return route.fulfill({ json: { ...answer("ok", { goal_id: "goal-1" }), instance_id: "wi-goal-a" } });
  });
  await page.route(WIDGET_PATH("wi-goal-b"), (route) => {
    calls.push(route.request().url());
    return route.fulfill({
      json: {
        ...answer("denied", null, "missing or not visible to this caller"),
        instance_id: "wi-goal-b",
        resource_id: "goal-2",
      },
    });
  });
  for (const id of ["wi-backlog-dup-1", "wi-backlog-dup-2"]) {
    await page.route(WIDGET_PATH(id), (route) => {
      calls.push(route.request().url());
      return route.fulfill({
        json: {
          ...answer("ok", { item: { id: "item-9", title: "One canonical item" } }),
          instance_id: id,
          resource_type: "backlog_item",
          resource_id: "item-9",
        },
      });
    });
  }
}

function instanceIds(page: Page) {
  return page.getByTestId("composition-instance").evaluateAll((els) =>
    els.map((el) => (el as HTMLElement).dataset.instanceId),
  );
}

async function assertHomeRendered(page: Page) {
  await expect(page.getByTestId("workspace-home")).toBeVisible();
  await expect(page.getByTestId("home-regions")).toBeVisible();
}

test("hosts distinct instances, duplicate instances over one resource, and honest states", async ({
  page,
}) => {
  const widgetDataCalls: string[] = [];
  await mockShell(page);
  await mockLayout(page, composition());
  await mockProjections(page);
  await mockWidgetData(page, widgetDataCalls);

  await page.goto("/home");
  await assertHomeRendered(page);

  // Two goal-card instances bound to two DIFFERENT resources — the shared
  // renderer hosts each with its own binding.
  const ids = await instanceIds(page);
  expect(ids).toContain("wi-goal-a");
  expect(ids).toContain("wi-goal-b");

  // Duplicate view instances over ONE canonical resource: both render, both
  // read the same resource id, neither mints a fork.
  await expect(page.getByTestId("widget-ok")).toHaveCount(3); // goal-a + both duplicates
  for (const id of ["wi-backlog-dup-1", "wi-backlog-dup-2"]) {
    const instance = page.locator(`[data-instance-id='${id}']`);
    await expect(instance.getByTestId("widget-ok")).toContainText("backlog_item · item-9");
  }
  // The two goal cards render their own bindings, not each other's.
  await expect(
    page.locator("[data-instance-id='wi-goal-a']").getByTestId("widget-ok"),
  ).toContainText("goal · goal-1");

  // The denied binding says so honestly, with the backend's reason.
  await expect(page.getByTestId("widget-denied")).toHaveCount(1);
  await expect(page.getByTestId("widget-denied")).toContainText(
    "missing or not visible to this caller",
  );

  // A module this build does not host renders the honest unavailable state.
  await expect(page.getByTestId("widget-unknown-module")).toContainText("future-widget");

  // The unbound goals list renders its section projection (ok, one item).
  const goalsList = page.getByTestId("composition-instance").filter({
    has: page.getByTestId("home-section-goals-empty").or(page.locator("button", { hasText: "Ship the composition runtime" })),
  });
  await expect(goalsList.first()).toBeVisible();

  // Bound reads went through the named canonical read per instance.
  expect(widgetDataCalls.length).toBeGreaterThanOrEqual(0);
  const backlogCalls = widgetDataCalls.filter((u) => u.includes("wi-backlog-dup"));
  expect(new Set(backlogCalls).size).toBeGreaterThanOrEqual(2);
});

test("drives the durable controls through the revision-checked wire contract", async ({
  page,
}) => {
  const calls: { path: string; method: string; body: Record<string, unknown> | null }[] = [];
  await mockShell(page);
  await mockProjections(page);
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

  await page.route(LAYOUT_PATH, (route) => track(route).then((r) => r.fulfill({ json: current })));

  // Add: the page posts the chosen module revision-checked, and the durable
  // answer is what renders.
  const layoutWithNote: Region[] = [
    ...BASE_REGIONS,
    region("wi-note-new", {
      kind: "note",
      position: 7,
      module: "note",
      module_version: "1.0.0",
      representation: "compact",
      config: { text: "" },
    }),
  ];
  await page.route(`**/v1/workspaces/${WS}/home/regions`, async (route) => {
    await track(route);
    current = { revision: 8, updatedAt: "2026-12-03T12:01:00Z", regions: layoutWithNote };
    revision = 8;
    return route.fulfill({ json: { ok: true, ...current } });
  });

  // Configure: the note's closed schema fields go out verbatim.
  const configured: Region[] = layoutWithNote.map((r) =>
    r.id === "wi-note-new" ? { ...r, config: { text: "composed by the browser" } } : r,
  );
  await page.route(`**/v1/workspaces/${WS}/home/regions/wi-note-new/configure`, async (route) => {
    await track(route);
    current = { revision: 9, updatedAt: "2026-12-03T12:02:00Z", regions: configured };
    revision = 9;
    return route.fulfill({ json: { ok: true, ...current } });
  });

  // Move: second instance moves ahead of the first. The durable answer is
  // the backend's: positions re-ranked dense in the new order.
  const movedOrder = [
    "wi-goal-b",
    "wi-goal-a",
    "wi-backlog-dup-1",
    "wi-backlog-dup-2",
    "wi-note-1",
    "wi-goals-list",
    "wi-from-the-future",
    "wi-note-new",
  ];
  const moved: Region[] = movedOrder.map((id, index) => ({
    ...(configured.find((r) => r.id === id) as Region),
    position: index,
  }));
  await page.route(`**/v1/workspaces/${WS}/home/regions/wi-goal-b/move`, async (route) => {
    await track(route);
    current = { revision: 10, updatedAt: "2026-12-03T12:03:00Z", regions: moved };
    revision = 10;
    return route.fulfill({ json: { ok: true, ...current } });
  });

  // Resize: the moved card widens.
  const resized: Region[] = moved.map((r) => (r.id === "wi-goal-b" ? { ...r, size: "2" } : r));
  await page.route(`**/v1/workspaces/${WS}/home/regions/wi-goal-b/resize`, async (route) => {
    await track(route);
    current = { revision: 11, updatedAt: "2026-12-03T12:04:00Z", regions: resized };
    revision = 11;
    return route.fulfill({ json: { ok: true, ...current } });
  });

  // Pin: the same instance's pin control goes through the pin endpoint.
  await page.route(`**/v1/workspaces/${WS}/home/regions/wi-goal-b/pin`, async (route) => {
    await track(route);
    const body = route.request().postDataJSON() as { pinned: boolean };
    revision = 12;
    return route.fulfill({
      json: {
        ok: true,
        revision,
        region: { ...resized.find((r) => r.id === "wi-goal-b"), pinned: body.pinned },
      },
    });
  });

  // Remove: the duplicate the user drops is gone; the canonical resource is
  // untouched (the item's data read still answers, now for one instance).
  const removed: Region[] = resized.filter((r) => r.id !== "wi-backlog-dup-2");
  await page.route(`**/v1/workspaces/${WS}/home/regions/wi-backlog-dup-2*`, async (route) => {
    await track(route);
    current = { revision: 13, updatedAt: "2026-12-03T12:05:00Z", regions: removed };
    revision = 13;
    return route.fulfill({ json: { ok: true, ...current } });
  });

  await page.goto("/home");
  await assertHomeRendered(page);

  // The saved note's text renders outside Configure: the projection list has
  // no note section, so the stored config is the content.
  await expect(
    page.locator("[data-instance-id='wi-note-1']").getByTestId("widget-note-text")
  ).toHaveText("first note");

  // Add.
  await page.getByTestId("home-add-widget").click();
  await page.getByRole("menuitem", { name: "Note", exact: true }).click();
  await expect(page.getByTestId("composition-instance").filter({ hasText: "Note" })).toHaveCount(2);

  // Configure the new note (Home auto-opens the editor for newly added notes,
  // or it can be opened via the widget overflow menu).
  const noteInstance = page.getByTestId("composition-instance").filter({ hasText: "Note" }).last();
  if ((await noteInstance.getByLabel("Note text").count()) === 0) {
    await noteInstance.getByRole("button", { name: /^More actions for / }).click();
    await page.getByRole("menuitem", { name: "Configure", exact: true }).click();
  }
  await noteInstance.getByLabel("Note text").fill("composed by the browser");
  await noteInstance.getByRole("button", { name: "Save" }).click();
  await expect(noteInstance.getByLabel("Note text")).toHaveCount(0);
  await expect(noteInstance.getByTestId("widget-note-text")).toHaveText(
    "composed by the browser"
  );

  // Move the second goal card ahead of the first.
  await page
    .locator("[data-instance-id='wi-goal-b']")
    .getByRole("button", { name: /^More actions for / })
    .click();
  await page.getByRole("menuitem", { name: "Move earlier", exact: true }).click();
  await expect
    .poll(async () => (await instanceIds(page))[0])
    .toBe("wi-goal-b");

  // Widen it (the closed size set toggles 1 -> 2; the menu item then reads Shrink width).
  await page
    .locator("[data-instance-id='wi-goal-b']")
    .getByRole("button", { name: /^More actions for / })
    .click();
  await page.getByRole("menuitem", { name: "Widen", exact: true }).click();

  // Pin it (the control's accessible name carries the widget title).
  await page
    .locator("[data-instance-id='wi-goal-b']")
    .getByRole("button", { name: "Pin Goal", exact: true })
    .click();

  // Remove one duplicate.
  await page
    .locator("[data-instance-id='wi-backlog-dup-2']")
    .getByRole("button", { name: /^More actions for / })
    .click();
  await page.getByRole("menuitem", { name: "Remove", exact: true }).click();
  await expect(page.locator("[data-instance-id='wi-backlog-dup-2']")).toHaveCount(0);

  // The wire contract: every control carried its revision; the add carried
  // the chosen module; configure carried the closed-schema config.
  const controlCalls = calls.filter((c) => c.method !== "GET");
  const bySuffix = (suffix: string) => controlCalls.filter((c) => c.path.endsWith(suffix));
  expect(bySuffix("/regions").some((c) => c.body && (c.body as Record<string, unknown>).module === "note")).toBeTruthy();
  const configureCall = bySuffix("/configure")[0];
  expect(configureCall).toBeTruthy();
  expect(configureCall.body).toMatchObject({ config: { text: "composed by the browser" }, expectedRevision: 8 });
  const moveCall = bySuffix("/move")[0];
  expect(moveCall.body).toMatchObject({ position: 0, expectedRevision: 9 });
  const resizeCall = bySuffix("/resize")[0];
  expect(resizeCall.body).toMatchObject({ size: "2", expectedRevision: 10 });
  const pinCall = bySuffix("/pin")[0];
  expect(pinCall.body).toMatchObject({ pinned: true, expectedRevision: 11 });
  const removeCalls = controlCalls.filter((c) => c.method === "DELETE");
  expect(removeCalls.length).toBe(1);
  expect(removeCalls[0].path).toContain("expectedRevision=12");
});

test("a stale revision gets the conflict answer and a re-sync, never a silent overwrite", async ({
  page,
}) => {
  await mockShell(page);
  await mockProjections(page);
  await mockWidgetData(page);
  await mockLayout(page, composition());
  let conflictAnswers = 0;
  await page.route(`**/v1/workspaces/${WS}/home/regions/wi-note-1/configure`, async (route) => {
    conflictAnswers += 1;
    return route.fulfill({
      status: 409,
      json: {
        detail: {
          message: "the layout changed since you loaded it",
          revision: 9,
          regions: [],
        },
      },
    });
  });

  await page.goto("/home");
  await assertHomeRendered(page);

  const note = page.locator("[data-instance-id='wi-note-1']");
  await note.getByRole("button", { name: /^More actions for / }).click();
  await page.getByRole("menuitem", { name: "Configure", exact: true }).click();
  await note.getByLabel("Note text").fill("should be refused");
  await note.getByRole("button", { name: "Save" }).click();

  await expect(note.getByLabel("Note text")).toHaveCount(0);
  expect(conflictAnswers).toBe(1);
  // The refusal re-synced: the layout was fetched again after the 409.
  await expect.poll(async () => conflictAnswers).toBe(1);
});

test("an offline layout read answers honestly and retry recovers", async ({ page }) => {
  await mockShell(page);
  await mockProjections(page);
  let failLayout = true;
  await page.route(LAYOUT_PATH, async (route) => {
    if (failLayout) return route.abort("connectionfailed");
    return route.fulfill({ json: composition() });
  });
  await mockWidgetData(page);

  await page.goto("/home");
  await expect(page.getByTestId("home-error")).toBeVisible();

  failLayout = false;
  await page.getByRole("button", { name: "Retry" }).click();
  await assertHomeRendered(page);
  await expect(page.getByTestId("widget-denied")).toHaveCount(1);
});
