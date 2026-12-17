/**
 * The Goal → Run → Goal inspection round trip renders canonical truth (#65).
 *
 * `services.goal_inspection` and `services.dag_run_inspection` serve the Goal
 * history and the run detail; `Goals.tsx` and `DagRuns.tsx` are their read-only
 * projection. This spec feeds both pages the exact response shapes those seams
 * serve — same ids, same statuses, no translation — and walks the navigation
 * the product contract asks for:
 *
 *   one Goal, one history (two runs, one failed child, one graph);
 *   a completed run is evidence, never a Goal verdict;
 *   Goal → Run → Goal with the strings each seam served;
 *   waiting-human stays distinguishable from plain failure;
 *   a stale deep link degrades to "Select a goal", not an error.
 *
 * Both doors are stubbed at the network edge, so no Goal, Run or Workspace
 * state is created on the shared test instance — the same rule
 * dag-run-button-truthfulness.spec.ts records for its socket frames.
 */

import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { loginAsPM, setupIfNeeded } from "./session";

test.describe.configure({ mode: "serial" });

let context: BrowserContext;
let page: Page;

const WORKSPACE_ID = "ws-goals-e2e";
const GOAL_ID = "goal-alpha-e2e";
const SUBGOAL_ID = "goal-beta-e2e";
const GRAPH_ID = "graph-launch-77";
const RUN_ID = "run-aaa11111";
const CHILD_RUN_ID = "run-bbb22222";
const PAUSED_RUN_ID = "run-ccc33333";

const workspaces = [
  {
    id: WORKSPACE_ID,
    persona_template_id: "pm_fleet",
    name: "Goal round trip",
    theme_id: "default",
    voice_tone_override: null,
    members: [],
    tool_bindings: [],
    active: true,
  },
];

/** One Run row exactly as `_run_evidence_row` serves it: the id and status
 *  copied from the run seam, lineage and Graph identity from the canonical
 *  Run, nothing minted. */
function runRow(overrides: Record<string, unknown>) {
  return {
    run_id: RUN_ID,
    canonical_run_id: RUN_ID,
    status: "completed",
    goal_revision: "3",
    dag_id: "dag-legacy-1",
    started_at: 1000,
    finished_at: 1060,
    error: null,
    parent_run_id: null,
    parent_node_run_id: null,
    actor_principal_id: "pmuser",
    persona_id: null,
    graph_id: GRAPH_ID,
    graph_name: "Launch graph",
    provenance: {},
    ...overrides,
  };
}

const alpha = {
  goal_id: GOAL_ID,
  workspace_id: WORKSPACE_ID,
  project_id: "proj-1",
  // No canonical Goal owner has recorded a verdict: the completed run below
  // must not render as one (ontology invariants 5 and 6).
  goal_state: null,
  goal_state_source: "not_recorded",
  goal_revision_seen: "3",
  goal_revisions: ["2", "3"],
  accountable_agent_id: "agent-prime",
  desired_state: "Launch the site",
  success_condition: "Site is live",
  stop_condition: null,
  success_conditions: ["Site is live"],
  stop_conditions: [],
  parent_goal_id: null,
  execution_disposition: "blocked",
  blocker: {
    run_id: CHILD_RUN_ID,
    canonical_run_id: CHILD_RUN_ID,
    status: "failed",
    error: "delivery node exhausted attempts",
  },
  selected_graphs: [{ graph_id: GRAPH_ID, name: "Launch graph" }],
  unmatched_pipelines: [],
  subgoals: [SUBGOAL_ID],
  run_count: 2,
  runs: [
    runRow({}),
    // A child run delegated by the first — same Goal, ONE history.
    runRow({
      run_id: CHILD_RUN_ID,
      canonical_run_id: CHILD_RUN_ID,
      status: "failed",
      error: "delivery node exhausted attempts",
      parent_run_id: RUN_ID,
      graph_id: null,
      graph_name: null,
    }),
  ],
};

const beta = {
  ...alpha,
  goal_id: SUBGOAL_ID,
  parent_goal_id: GOAL_ID,
  subgoals: [],
  // A human pause is distinct from a failure, but is not a failure blocker.
  execution_disposition: "waiting_human",
  blocker: null,
  run_count: 1,
  runs: [
    runRow({
      run_id: PAUSED_RUN_ID,
      canonical_run_id: PAUSED_RUN_ID,
      status: "paused",
      error: "waiting on approval",
      graph_id: null,
      graph_name: null,
    }),
  ],
};

function runDetail(id: string, withGoalContext: boolean) {
  return {
    id,
    canonical_run_id: id,
    status: "completed",
    user_id: "pmuser",
    started_at: 1000,
    finished_at: 1060,
    event_count: 0,
    node_states: {},
    events: [],
    node_runs: [
      {
        node_run_id: `nr-${id}`,
        node_id: "launch",
        ordinal: 0,
        status: "completed",
        started_at: 1001,
        finished_at: 1050,
        result: null,
        error: null,
        attempts: [
          {
            attempt_id: `at-${id}`,
            ordinal: 0,
            status: "completed",
            runtime_id: "rt-local-1",
            executor_id: "exec-1",
            started_at: 1001,
            finished_at: 1050,
            result: null,
            error: null,
            cancellation_cause: null,
          },
        ],
      },
    ],
    ...(withGoalContext ? { goal_context: { goal_id: GOAL_ID, goal_revision: "3" } } : {}),
    workspace_id: WORKSPACE_ID,
  };
}

async function stubGoalDoors(p: Page, goals: object[]) {
  await p.route(/\/v1\/workspaces\/[^/]+\/goals(\?.*)?$/, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(goals) });
  });
  // The run detail each Goal row links to: the #1036 seam's exact response.
  await p.route(/\/v1\/dag-runs\/[^/?]+$/, async (route) => {
    const id = new URL(route.request().url()).pathname.split("/").pop() ?? "";
    // Only the run this Goal history names carries the recorded Goal context;
    // a run admitted outside any Goal relays no goal_context key at all.
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(runDetail(id, id === RUN_ID)),
    });
  });
  await p.route(/\/v1\/dag-runs(\?.*)?$/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify([
        { id: RUN_ID, user_id: "pmuser", started_at: 1000, finished_at: 1060, event_count: 0, node_states: {} },
      ]),
    });
  });
  await p.route(/\/v1\/dag-runs\/[^/]+\/events$/, async (route) => {
    await route.fulfill({ status: 200, contentType: "text/event-stream", body: "" });
  });
}

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext({ baseURL: test.info().project.use.baseURL });
  await context.addInitScript(() => {
    window.localStorage.setItem("hive_onboarded", "1");
  });
  page = await context.newPage();
  await setupIfNeeded(page);
  await loginAsPM(page);
  await page.route(/\/v1\/workspaces(\?.*)?$/, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(workspaces) });
  });
  await stubGoalDoors(page, [alpha, beta]);
});

test.afterAll(async () => {
  await context.close();
});

async function openGoalFromNav(p: Page) {
  // #2862: Goals holds no permanent nav row (ADR-120326-b51e decision 1);
  // the deep link is the URL-only entry until its #2274 row burns.
  await p.goto("/goals", { waitUntil: "domcontentloaded" });
  await expect(p.getByRole("heading", { name: "Goals", exact: true })).toBeVisible();
}

test("one Goal with two runs is one history carrying the seam's exact ids", async () => {
  await openGoalFromNav(page);
  // Both goals are listed with their disposition; the parent is one entry
  // with both runs counted, not two pseudo-tasks.
  await expect(page.getByText("goal-alpha-e2e")).toBeVisible();
  const alphaButton = page.getByRole("button", { name: /goal-alpha-e2e/ });
  await expect(alphaButton).toContainText("2");
  await alphaButton.click();
  await expect(page).toHaveURL(new RegExp(`goal=${GOAL_ID}$`));
  // The seam's exact revision, agent and desired state — not a UI-local copy.
  await expect(page.getByText("revision 3")).toBeVisible();
  await expect(page.getByText("agent-prime")).toBeVisible();
  await expect(page.getByText("Launch the site")).toBeVisible();
  await expect(page.getByText("Site is live")).toBeVisible();
  // Both runs of the ONE history, with the run seam's statuses verbatim.
  const runsTable = page.getByRole("table");
  await expect(runsTable).toContainText(RUN_ID);
  await expect(runsTable).toContainText(CHILD_RUN_ID);
  await expect(runsTable).toContainText("completed");
  await expect(runsTable).toContainText("failed");
  await expect(runsTable).toContainText("started by another run");
});

test("a completed run is evidence and never renders the Goal completed", async () => {
  await openGoalFromNav(page);
  await page.getByRole("button", { name: /goal-alpha-e2e/ }).click();
  // The verdict banner names the absent canonical state even though the
  // history's first run completed.
  await expect(page.getByText(/Goal outcome: not recorded/)).toBeVisible();
  await expect(page.getByText(/execution evidence/)).toBeVisible();
});

test("Graph → Run navigation opens the graph's canonical run evidence", async () => {
  await openGoalFromNav(page);
  await page.getByRole("button", { name: /goal-alpha-e2e/ }).click();
  // The Approach card links the selected Graph through the run that carried
  // it — a real Graph → Run path, not a snapshot id posing as a DAG id.
  await page.getByRole("button", { name: new RegExp(GRAPH_ID) }).click();
  await expect(page).toHaveURL(new RegExp(`/dag-runs\\?run=${RUN_ID}$`));
});

test("Goal → Run → Goal round trip keeps the seam's identities", async () => {
  await openGoalFromNav(page);
  await page.getByRole("button", { name: /goal-alpha-e2e/ }).click();
  // Click the completed run's Run button (#2555 extracted the run history
  // into GoalRunInspector: the interactive element is now the semantic Run
  // button, not the whole row).
  await page
    .getByRole("row", { name: new RegExp(RUN_ID) })
    .getByRole("button", { name: new RegExp(RUN_ID) })
    .click();
  await expect(page).toHaveURL(new RegExp(`/dag-runs\\?run=${RUN_ID}$`));
  // The execution evidence panel is the NodeRun/Attempt tree, verbatim.
  const evidence = page.getByLabel("Canonical execution evidence");
  await expect(evidence).toBeVisible();
  await expect(evidence).toContainText("launch");
  await expect(evidence).toContainText(`nr-${RUN_ID}`);
  await expect(evidence).toContainText(`at-${RUN_ID}`);
  // And the back-link names the Goal context the run itself recorded —
  // exactly the strings the Goal view grouped it under.
  const back = page.getByRole("button", { name: new RegExp(`Goal: ${GOAL_ID}`) });
  await expect(back).toContainText("revision 3");
  await back.click();
  await expect(page).toHaveURL(new RegExp(`/goals\\?goal=${GOAL_ID}&ws=${WORKSPACE_ID}$`));
  await expect(page.getByRole("heading", { name: "Goals", exact: true })).toBeVisible();
  await expect(page.getByText("revision 3")).toBeVisible();
});

test("waiting-human is distinguishable from plain failure", async () => {
  await openGoalFromNav(page);
  await page.getByRole("button", { name: new RegExp(SUBGOAL_ID) }).click();
  await expect(page).toHaveURL(new RegExp(`goal=${SUBGOAL_ID}$`));
  // The subgoal link was the Goal's own delegation lineage; the detail says
  // so and renders the HITL disposition, not a failure badge.
  await expect(page.getByText(new RegExp(`Delegated from.*${GOAL_ID}`, "s"))).toBeVisible();
  await expect(page.getByText("Waiting for you").first()).toBeVisible();
  // A human pause is not a failure blocker: `_blocker` names only
  // failed/timed-out Runs (services/goal_inspection.py:154-164), so the paused
  // Run's own recorded error is the evidence and no Blocker badge is invented
  // for it. Asserting the absence is the distinguishable part.
  await expect(page.getByText(/Blocker:/)).toHaveCount(0);
  await expect(page.getByText("waiting on approval").first()).toBeVisible();
  // The parent Goal's failed child Run *is* a blocker, so the two
  // dispositions render differently rather than sharing one badge.
  await page.goto(`/goals?goal=${GOAL_ID}&ws=${WORKSPACE_ID}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText(/Blocker: run .+ finished as failed/)).toBeVisible();
});

test("a run outside any Goal relays no Goal link, and a stale deep link degrades honestly", async () => {
  // The child run's detail carries no goal_context: the run surface must not
  // invent a back-link for it.
  await page.goto(`/dag-runs?run=${CHILD_RUN_ID}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: "Runs", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /Goal: / })).toHaveCount(0);
  // A bookmark for a purposed goal lands on the selection prompt — the
  // page's honest empty selection, never an error banner.
  await page.goto(`/goals?goal=goal-never-was&ws=${WORKSPACE_ID}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("Select a goal")).toBeVisible();
  await expect(page.getByText("Couldn't load goals.")).toHaveCount(0);
});

/** Isolate delivery from history: these tests deliberately send no legacy
 * node frames. The canonical detail endpoint is the only source of changes. */
async function controlledRunPage() {
  const fresh = await context.newPage();
  await fresh.clock.install();
  await fresh.addInitScript(() => {
    const sources: (EventTarget & { url: string; closed: boolean })[] = [];
    class InspectionEventSource extends EventTarget {
      closed = false;
      constructor(public url: string) {
        super();
        sources.push(this);
      }
      close() { this.closed = true; }
    }
    Object.assign(window, { EventSource: InspectionEventSource, inspectionSources: sources });
  });
  await stubGoalDoors(fresh, [alpha]);
  return fresh;
}

test("canonical status and Attempts refresh without legacy event delivery", async () => {
  const fresh = await controlledRunPage();
  try {
    let state = "running";
    let unavailable = false;
    await fresh.route(`**/v1/dag-runs/${RUN_ID}`, async (route) => {
      if (unavailable) return route.fulfill({ status: 503, json: { detail: "unavailable" } });
      const detail = runDetail(RUN_ID, true);
      detail.status = state;
      detail.node_runs[0].status = state;
      detail.node_runs[0].attempts[0].status = state;
      await route.fulfill({ json: detail });
    });
    await fresh.goto(`/dag-runs?run=${RUN_ID}`);
    const evidence = fresh.getByLabel("Canonical execution evidence");
    await expect(evidence).toContainText("Attempt 0: running");
    state = "completed";
    await fresh.clock.fastForward(10_000);
    await expect(evidence).toContainText("Attempt 0: completed");
    await expect(fresh.getByLabel("Run status")).toHaveText("completed");
    // A canonical-only run must not acquire the fixed demo topology.
    await expect(fresh.getByLabel("Legacy activity sketch")).toHaveCount(0);
    unavailable = true;
    await fresh.clock.fastForward(10_000);
    await expect(fresh.getByRole("alert")).toContainText("unavailable");
    unavailable = false;
    await fresh.clock.fastForward(10_000);
    await expect(fresh.getByRole("alert")).toHaveCount(0);
  } finally {
    await fresh.close();
  }
});

test("reconnect and resync re-read canonical detail without a poll tick", async () => {
  const fresh = await controlledRunPage();
  try {
    let state = "running";
    await fresh.route(`**/v1/dag-runs/${RUN_ID}`, async (route) => {
      const detail = runDetail(RUN_ID, true);
      detail.node_runs[0].attempts[0].status = state;
      await route.fulfill({ json: detail });
    });
    await fresh.goto(`/dag-runs?run=${RUN_ID}`);
    const evidence = fresh.getByLabel("Canonical execution evidence");
    await expect(evidence).toContainText("Attempt 0: running");
    for (const [event, outcome] of [["open", "yielded"], ["pm_resync", "completed"]]) {
      state = outcome;
      await fresh.evaluate((name) => {
        const sources = (window as unknown as { inspectionSources: EventTarget[] }).inspectionSources;
        sources.at(-1)!.dispatchEvent(new Event(name));
      }, event);
      await expect(evidence).toContainText(`Attempt 0: ${outcome}`);
    }
  } finally {
    await fresh.close();
  }
});

test("a late detail response cannot open a stream for a deselected Run", async () => {
  const fresh = await controlledRunPage();
  let release: () => void = () => {};
  const delayed = new Promise<void>((resolve) => { release = resolve; });
  try {
    await fresh.route(`**/v1/dag-runs/${CHILD_RUN_ID}`, async (route) => {
      await delayed;
      await route.fulfill({ json: runDetail(CHILD_RUN_ID, false) });
    });
    const pending = fresh.waitForRequest(`**/v1/dag-runs/${CHILD_RUN_ID}`);
    await fresh.goto(`/dag-runs?run=${CHILD_RUN_ID}`);
    await pending;
    await fresh.getByRole("button", { name: /run-aaa1/ }).click();
    await expect(fresh.getByLabel("Canonical execution evidence")).toContainText(`at-${RUN_ID}`);
    const oldResponse = fresh.waitForResponse(`**/v1/dag-runs/${CHILD_RUN_ID}`);
    release();
    await (await oldResponse).finished();
    // Flush the completed response through the page before inspecting streams.
    await fresh.clock.fastForward(1);
    const sources = await fresh.evaluate(() =>
      (window as unknown as { inspectionSources: { url: string; closed: boolean }[] })
        .inspectionSources.map(({ url, closed }) => ({ url, closed })),
    );
    // Run streams only: the signed-in shell also holds the app-wide
    // `/v1/events/stream` open, which is not a Run's stream and is not what
    // a late detail response could wrongly open.
    expect(
      sources
        .filter((source) => !source.closed && source.url.startsWith("/v1/dag-runs/"))
        .map((source) => source.url),
    ).toEqual([`/v1/dag-runs/${RUN_ID}/events`]);
    await expect(fresh.getByLabel("Canonical execution evidence")).not.toContainText(`at-${CHILD_RUN_ID}`);
  } finally {
    release();
    await fresh.close();
  }
});

test("no recorded work renders the honest empty page", async () => {
  // A second page in the SAME authenticated context, with its own routing
  // stubs: the workspace's Goal door answers empty, exactly as a freshly
  // provisioned Workspace does. The context is already logged in, so no
  // setup/login call belongs here — the login form would never render.
  const fresh = await context.newPage();
  await fresh.route(/\/v1\/workspaces(\?.*)?$/, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(workspaces) });
  });
  await stubGoalDoors(fresh, []);
  await fresh.goto("/goals", { waitUntil: "domcontentloaded" });
  await expect(fresh.getByRole("heading", { name: "Goals", exact: true })).toBeVisible();
  await expect(fresh.getByText("No goals yet")).toBeVisible();
  await fresh.close();
});
