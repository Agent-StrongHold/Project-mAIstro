import { expect, test } from "@playwright/test";
import { fileURLToPath } from "node:url";
import type { ViteDevServer } from "vite";
import type { GoalView, RunEvidence } from "../src/lib/goalInspection";
import type {} from "./fixtures/goal-inspector";

function run(overrides: Partial<RunEvidence> = {}): RunEvidence {
  return {
    run_id: "run-canonical", canonical_run_id: "run-canonical", dag_id: "legacy-dag",
    status: "completed", goal_revision: "3", graph_id: "graph-canonical", graph_name: "Plan",
    started_at: null, finished_at: null, error: null, parent_run_id: null,
    parent_node_run_id: null, actor_principal_id: null, persona_id: null,
    provenance: {}, ...overrides,
  };
}

function goal(goalId: string, runs = [run()]): GoalView {
  return {
    goal_id: goalId, workspace_id: "ws-canonical", project_id: "project-canonical",
    goal_state: null, goal_state_source: "not_recorded", goal_revision_seen: "3",
    goal_revisions: ["3"], accountable_agent_id: null, desired_state: null,
    success_condition: null, stop_condition: null, success_conditions: [], stop_conditions: [],
    parent_goal_id: null, execution_disposition: "evidence_settled", blocker: null,
    selected_graphs: [], unmatched_pipelines: [], subgoals: [], run_count: runs.length, runs,
  };
}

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

test.beforeEach(async ({ page }) => {
  // Use the real component with a route-free host, not a copied renderer.
  // Keep Vite's transformed HTML/React refresh preamble, replacing only the
  // application entry with the fixture. No test route enters production.
  await page.route("**/src/main.tsx", (route) => route.fulfill({
    contentType: "application/javascript",
    body: 'import "/e2e/fixtures/goal-inspector.tsx";',
  }));
  await page.goto(new URL("inspector-harness", serverUrl).href);
  await page.waitForFunction(() => typeof window.renderInspectors === "function");
});

test("two representations of one canonical Run dispatch only their own host action by keyboard", async ({ page }) => {
  const apiCalls: string[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.startsWith("/v1/")) apiCalls.push(request.url());
  });
  await page.evaluate((views) => window.renderInspectors(views), [goal("goal-a"), goal("goal-b")]);
  const first = page.getByRole("region", { name: "goal-a", exact: true });
  const second = page.getByRole("region", { name: "goal-b", exact: true });
  await expect(first.getByRole("table", { name: "Runs for goal-a" })).toBeVisible();
  await first.getByRole("button", { name: "run-canonical", exact: true }).focus();
  await page.keyboard.press("Enter");
  await second.getByRole("button", { name: "run-canonical", exact: true }).focus();
  await page.keyboard.press("Space");
  expect(await page.evaluate(() => window.openedRuns)).toEqual([
    { goalId: "goal-a", runId: "run-canonical" },
    { goalId: "goal-b", runId: "run-canonical" },
  ]);
  // No hidden page endpoint, navigation, execution authority or translation.
  expect(apiCalls).toEqual([]);
  await expect(page).toHaveURL(/\/inspector-harness$/);
});

test("lineage, errors and hostile provenance stay literal; disclosure never opens a Run", async ({ page }) => {
  const hostile = '<img src=x onerror="window.injected=true">';
  const view = goal("goal-lineage", [run({
    run_id: "child-run", status: "future-status", goal_revision: "historical-revision",
    parent_run_id: "parent-run", parent_node_run_id: "node-run-parent",
    actor_principal_id: "actor-original", persona_id: "persona-original",
    error: hostile, provenance: { source: hostile },
  })]);
  await page.evaluate((views) => window.renderInspectors(views), [view]);
  const row = page.getByRole("row").filter({ has: page.getByRole("button", { name: "child-run", exact: true }) });
  await expect(row.getByRole("cell", { name: "future-status", exact: true })).toBeVisible();
  await expect(row.getByRole("cell", { name: "historical-revision", exact: true })).toBeVisible();
  await expect(row.getByRole("cell", { name: hostile, exact: true })).toBeVisible();
  await expect(row.getByRole("cell", { name: "—", exact: true })).toBeVisible();
  await expect(row).toContainText("requested by actor-original");
  await expect(row).toContainText("persona persona-original");
  await row.getByText("Recorded provenance", { exact: true }).click();
  await expect(row.locator("pre")).toHaveText(JSON.stringify({ source: hostile }, null, 2));
  await expect(row).toContainText("Parent step: node-run-parent");
  expect(await page.evaluate(() => window.openedRuns)).toEqual([]);
  await row.getByRole("button", { name: "parent-run", exact: true }).click();
  expect(await page.evaluate(() => window.openedRuns)).toEqual([{ goalId: "goal-lineage", runId: "parent-run" }]);
  await expect(page.locator("img")).toHaveCount(0);
  expect(await page.evaluate(() => "injected" in window)).toBe(false);
});

test("shipped Goals page consumes the inspector and resolves its canonical navigation callback", async ({ page }) => {
  const view = goal("goal-page");
  const reads: string[] = [];
  await page.route("**/v1/workspaces/ws-canonical/goals?limit=100", (route) => {
    reads.push(route.request().method());
    return route.fulfill({ contentType: "application/json", body: JSON.stringify([view]) });
  });
  await page.evaluate(() => window.renderGoalsPage("ws-canonical", "goal-page"));
  await expect(page.getByRole("table", { name: "Runs for goal-page" })).toBeVisible();
  await expect(page.getByText(/Goal outcome: not recorded/)).toBeVisible();
  await expect(page.getByRole("cell", { name: "completed", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "run-canonical", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByLabel("Run destination")).toHaveText("/dag-runs?run=run-canonical");
  expect(reads).toEqual(["GET"]);
});

test("empty history is honest and replacement props remove old evidence and callbacks", async ({ page }) => {
  await page.evaluate((views) => window.renderInspectors(views), [goal("goal-old")]);
  await expect(page.getByRole("button", { name: "run-canonical", exact: true })).toBeVisible();
  await page.evaluate((views) => window.renderInspectors(views), [goal("goal-empty", [])]);
  await expect(page.getByText("No recorded runs for this goal yet.", { exact: true })).toBeVisible();
  await expect(page.getByRole("table")).toHaveCount(0);
  await expect(page.getByRole("button")).toHaveCount(0);
  await expect(page.getByText("Runs (0)", { exact: true })).toBeVisible();
  await page.evaluate((views) => window.renderInspectors(views), [goal("goal-new", [run({ run_id: "replacement-run" })])]);
  await page.getByRole("button", { name: "replacement-run", exact: true }).click();
  expect(await page.evaluate(() => window.openedRuns)).toEqual([{ goalId: "goal-new", runId: "replacement-run" }]);
  await expect(page.getByRole("table", { name: "Runs for goal-old" })).toHaveCount(0);
});
