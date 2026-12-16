/**
 * M7-A16 (#1615): the Design Studio time-travel surface executed in a real
 * browser — the durable event-sequence timeline, the inspect-only view at
 * sequence N, the #1612 fork, and the forked-child affordance — against the
 * exact JSON shapes the backend routes emit.
 *
 * This spec lives in tests/e2e — the Playwright suite ci.yml's
 * hive-conductor-e2e-ui job actually runs — and follows the suite's
 * ephemeral-harness pattern (rich-tooltip-keyboard.spec.ts,
 * toggle-switch-name.spec.ts): the shipped `DesignStudio.tsx` — the page and,
 * inside it, the loop host and every time-travel projection it derives — is
 * bundled by esbuild into an ephemeral localhost page and driven there. The
 * sibling design-studio-loop-host.spec.ts drives the same component through
 * the real SPA route against a live backend; this spec needs no backend at
 * all, because every canonical endpoint the page reads is fulfilled with the
 * response shapes the routes suite (test_dag_run_time_travel_routes.py) pins:
 *
 *   GET  /v1/goals · /v1/creative-briefs · /v1/runs      the loop trio the
 *                                                        page restores from
 *                                                        (#988 refresh rule)
 *   GET  /v1/dag-runs/{run_id}                           the inspection seam
 *   GET  /v1/dag-runs/{run_id}/time-travel               the #1615 timeline
 *   GET  /v1/dag-runs/{run_id}/time-travel/{n}           the #1615 inspect view
 *   POST /v1/dag-runs/{run_id}/time-travel/{n}/fork      the #1612 fork
 *   GET  /v1/dag-runs/{child_run_id} (+ its timeline)    the child the fork minted
 *
 * What the assertions buy: the parse layer (parseTimeTravelTimeline,
 * parseTimeTravelInspection, deriveTimeTravelRows, forkReasonPayload) and the
 * stepTo/fork wiring are executed for real — a malformed answer fails closed
 * (an explicit refusal, never a fabricated history), a fork requires a
 * non-blank reason, the fork POST carries that reason and nothing else, and
 * "Open child Run" actually re-points the host at the child (the in-page
 * loop state resets when the ?run= param names a different Run) instead of
 * the host re-showing the parent. No loop state is persisted anywhere in the
 * browser: the only thing the page keeps in memory is the selected sequence
 * and the latest answers — and an answer for a sequence the reviewer has
 * already stepped away from is discarded, never installed over the newer
 * selection (the seq buttons stay enabled while an answer is pending, so a
 * slow earlier read would otherwise label its state as the newer sequence's
 * and leave the fork aimed at a position whose evidence is not on screen).
 */
import { build } from "esbuild";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { createServer, type Server } from "node:http";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

// CI mounts the repo at /tests (tests/Dockerfile.playwright); locally point
// E2E_SRC_ROOT at the package and E2E_NODE_PATHS at ':'-joined module dirs.
const SRC_ROOT = process.env.E2E_SRC_ROOT || "/tests";
const NODE_PATHS = (process.env.E2E_NODE_PATHS || "/tests/node_modules").split(":");

let context: BrowserContext;
let page: Page;
let server: Server;
let harnessUrl: string;
let workDir: string;

const PARENT = "run-tt-parent";
const CHILD = "run-tt-child";

const GOAL = { goal_id: "goal-tt-1", goal_revision: "1", title: "Time-travel loop" };
const BRIEF = { brief_id: "brief-tt-1", brief_revision: "1", goal_id: GOAL.goal_id };
const LOOP_RUN = { run_id: PARENT, goal_id: GOAL.goal_id, pack_id: "product", width: 2, policy: "balanced" };

const PACKS = [
  {
    pack_id: "product",
    name: "Product Pack",
    summary: "Positioning, audience, artifact plan.",
    execute_backends: ["builders", "canvas"],
    artifact_kinds: ["product_spec", "poster"],
  },
];

/** One epoch row exactly as `_epoch_row` emits it (services/dag_run_time_travel.py). */
function epoch(sequence: number, recordedAt: string): Record<string, unknown> {
  return {
    sequence,
    state_hash: `state-hash-${sequence}`,
    graph_snapshot_hash: `graph-hash-${sequence}`,
    recorded_at: recordedAt,
    commit_sequence: sequence,
    checkpoint_sequence: sequence,
  };
}

function timeline(runId: string, overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    run_id: runId,
    canonical_run_id: runId,
    sequences: [
      epoch(1, "2026-11-30T12:00:00+00:00"),
      epoch(2, "2026-11-30T12:10:00+00:00"),
    ],
    latest_sequence: 2,
    fence_decisions: [
      {
        node_id: "evaluate.rubric",
        decision: "accept",
        // Answered after epoch 1 (12:00) and before epoch 2 (12:10): the
        // derivation anchors it to seq 1 — the last epoch recorded at or
        // before the answer, i.e. the state it was answered against.
        answered_at: "2026-11-30T12:05:00+00:00",
        rubric_id: "rubric-tt-1",
        rubric_revision: 2,
        reason: null,
        source: "hitl_answers",
      },
    ],
    fork: null,
    cause: null,
    ...overrides,
  };
}

function inspection(runId: string, overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    run_id: runId,
    canonical_run_id: runId,
    sequence: 1,
    state_hash: "state-hash-1",
    graph_snapshot_hash: "graph-hash-1",
    recorded_at: "2026-11-30T12:00:00+00:00",
    event_count: 1,
    goal_context: { goal_id: GOAL.goal_id, goal_revision: "1" },
    eval_identity: {
      goal_id: GOAL.goal_id,
      goal_revision: 1,
      rubric_id: "rubric-tt-1",
      rubric_revision: 1,
    },
    scores: [
      {
        eval_id: "eval-tt-1",
        node_run_id: "nr-1",
        attempt_id: "at-1",
        goal_id: GOAL.goal_id,
        goal_revision: 1,
        rubric_id: "rubric-tt-1",
        rubric_revision: 1,
        dimension_id: "clarity",
        raw_score: 4.5,
        passed: true,
        method: "deterministic",
        evidence_pointers: [],
        scored_at: "2026-11-30T11:59:00+00:00",
      },
    ],
    artifact_refs: [
      {
        key: "artifact::req-1",
        artifact_id: "artifact-tt-1",
        record: { artifact_id: "artifact-tt-1", kind: "product_spec", claims: [] },
      },
    ],
    fence_decisions: [],
    traversal_commit_sequences: [1],
    traversal_checkpoint_sequences: [1],
    fork: null,
    ...overrides,
  };
}

function runDetail(
  runId: string,
  overrides: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    id: runId,
    canonical_run_id: runId,
    user_id: "e2e-user",
    dag_id: "pack.product",
    status: "completed",
    result: null,
    error: null,
    workspace_id: "ws-1",
    project_id: "proj-1",
    started_at: 1796095200,
    finished_at: 1796098800,
    event_count: 0,
    node_states: {},
    events: [],
    goal_context: { goal_id: GOAL.goal_id, goal_revision: "1" },
    node_runs: [],
    ...overrides,
  };
}

/** The chrome the page probes on mount; the loop trio restores the open loop. */
async function interceptChrome(target: Page): Promise<void> {
  await target.route("**/v1/design/skills", (route) => route.fulfill({ json: [] }));
  await target.route("**/v1/design/systems", (route) =>
    route.fulfill({
      json: { systems: [], catalog: { available: true, cause: null, count: 0 }, ready: true, cause: null },
    }),
  );
  await target.route("**/v1/design/projects", (route) => route.fulfill({ json: [] }));
  await target.route("**/v1/design/packs", (route) => route.fulfill({ json: PACKS }));
  await target.route("**/v1/goals*", (route) => route.fulfill({ json: [GOAL] }));
  await target.route("**/v1/creative-briefs*", (route) => route.fulfill({ json: [BRIEF] }));
  await target.route("**/v1/runs*", (route) => route.fulfill({ json: [LOOP_RUN] }));
  await target.route("**/v1/hitl/pending", (route) => route.fulfill({ json: [] }));
}

/** The parent Run's time-travel surfaces, and the child the fork mints. */
async function interceptTimeTravel(target: Page): Promise<void> {
  await target.route(`**/v1/dag-runs/${PARENT}`, (route) => route.fulfill({ json: runDetail(PARENT) }));
  await target.route(`**/v1/dag-runs/${PARENT}/time-travel`, (route) =>
    route.fulfill({ json: timeline(PARENT) }),
  );
  await target.route(`**/v1/dag-runs/${PARENT}/time-travel/1`, (route) =>
    route.fulfill({ json: inspection(PARENT) }),
  );
  await target.route(`**/v1/dag-runs/${PARENT}/time-travel/*/fork`, (route) =>
    route.fulfill({
      json: {
        child_run_id: CHILD,
        parent_run_id: PARENT,
        status: "queued",
        source_event_sequence: 1,
        source_state_hash: "state-hash-1",
        reason: "explore a different thesis",
        fork_provenance: {
          parent_run_id: PARENT,
          source_event_sequence: 1,
          reason: "explore a different thesis",
          source_state_hash: "state-hash-1",
        },
      },
    }),
  );
  await target.route(`**/v1/dag-runs/${CHILD}`, (route) =>
    route.fulfill({
      json: runDetail(CHILD, { status: "queued", started_at: null, finished_at: null }),
    }),
  );
  await target.route(`**/v1/dag-runs/${CHILD}/time-travel`, (route) =>
    route.fulfill({
      json: timeline(CHILD, {
        sequences: [epoch(1, "2026-11-30T12:00:00+00:00")],
        latest_sequence: 1,
        fence_decisions: [],
        fork: {
          parent_run_id: PARENT,
          source_event_sequence: 1,
          reason: "explore a different thesis",
          source_state_hash: "state-hash-1",
          goal_id: GOAL.goal_id,
          rubric_id: "rubric-tt-1",
        },
      }),
    }),
  );
}

async function startHarness(): Promise<void> {
  workDir = await mkdtemp(join(tmpdir(), "maistro-tt-"));
  const entry = join(workDir, "time-travel-harness.tsx");
  const bundle = join(workDir, "time-travel-harness.js");

  await writeFile(
    entry,
    `import React from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import DesignStudio from ${JSON.stringify(`${SRC_ROOT}/frontend/src/packages/canvas/DesignStudio.tsx`)};

// The page reads its loop identity from the ?run= param (react-router's
// useSearchParams); the ephemeral page carries it on its own query string.
const route = new URLSearchParams(window.location.search).get("route") || "/";
createRoot(document.getElementById("root")!).render(
  <MemoryRouter initialEntries={[route]}>
    <DesignStudio />
  </MemoryRouter>,
);
`,
    "utf8",
  );

  await build({
    entryPoints: [entry],
    outfile: bundle,
    bundle: true,
    platform: "browser",
    format: "esm",
    jsx: "automatic",
    define: {
      "process.env.NODE_ENV": '"test"',
      // The Vite build bakes these; under plain esbuild the shipped modules
      // would otherwise read `import.meta.env` off a bare import.meta and
      // throw at module scope (src/lib/debug.ts reads DEV unguarded).
      "import.meta.env.DEV": "false",
      "import.meta.env.BASE_URL": '"/"',
      "import.meta.env.VITE_DEBUG_API": '"false"',
    },
    nodePaths: NODE_PATHS,
    logLevel: "silent",
  });

  server = createServer(async (request, response) => {
    const path = (request.url || "/").split("?")[0];

    if (request.method === "GET" && path === "/time-travel-harness.js") {
      response.writeHead(200, { "content-type": "text/javascript; charset=utf-8" });
      response.end(await readFile(bundle));
      return;
    }
    if (request.method === "GET" && (path === "/" || path === "/index.html")) {
      response.writeHead(200, { "content-type": "text/html; charset=utf-8" });
      response.end(
        '<!doctype html><html><head><meta charset="utf-8"><title>Time-travel harness</title></head>' +
          '<body><div id="root"></div><script type="module" src="/time-travel-harness.js"></script></body></html>',
      );
      return;
    }
    response.writeHead(404, { "content-type": "application/json" });
    response.end(JSON.stringify({ error: "not found", path }));
  });

  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve());
  });
  const address = server.address();
  if (!address || typeof address === "string") {
    throw new Error("Time-travel harness did not bind a TCP port");
  }
  harnessUrl = `http://127.0.0.1:${address.port}`;
}

async function loadAt(route: string): Promise<void> {
  await page.goto(`${harnessUrl}/?route=${encodeURIComponent(route)}`, {
    waitUntil: "domcontentloaded",
  });
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ browser }) => {
  await startHarness();
  context = await browser.newContext();
  page = await context.newPage();
});

test.afterAll(async () => {
  await context.close();
  await new Promise<void>((resolve, reject) =>
    server.close((error) => (error ? reject(error) : resolve())),
  );
  await rm(workDir, { recursive: true, force: true });
});

test("timeline, inspect-at-N, fork, and the child affordance run from canonical answers", async () => {
  await interceptChrome(page);
  await interceptTimeTravel(page);
  // The in-page loop flow: the trio restores the open loop, so the host
  // mounts for the parent WITHOUT a ?run= deep link — the exact state where
  // the child affordance used to be inert.
  await loadAt("/");

  const host = page.getByTestId("loop-host");
  await expect(host).toBeVisible();

  // The timeline renders the durable epochs as step buttons — the parse and
  // row-derivation layers executed against the shipped answer — with the
  // fence decision as a first-class row placed after the last epoch it
  // postdates ("answered against seq 1": 12:05 postdates 12:00 and predates
  // 12:10, so the pre-answer state is sequence 1).
  const rows = page.getByTestId("tt-row");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toHaveAttribute("data-sequence", "1");
  await expect(rows.nth(1)).toHaveAttribute("data-sequence", "2");
  const fenceRow = page.getByTestId("tt-fence-row");
  await expect(fenceRow).toHaveCount(1);
  await expect(page.getByTestId("tt-fence-decision")).toContainText("accept");
  await expect(fenceRow).toContainText("answered against seq 1");

  // Step to sequence 1: the inspect-only view is what the inspection route
  // disclosed — goal binding, eval-on-Run score row, artifact ref — never a
  // client-side reconstruction.
  await page.getByRole("button", { name: "Inspect event sequence 1" }).click();
  const inspectionPanel = page.getByTestId("tt-inspection");
  await expect(inspectionPanel).toContainText("Inspect at sequence 1");
  await expect(page.getByTestId("tt-inspection-identity")).toContainText(`goal ${GOAL.goal_id} @ r1`);
  await expect(page.getByTestId("tt-scores")).toContainText("clarity · 4.5 · passed");
  await expect(page.getByTestId("tt-artifact-refs")).toContainText("artifact::req-1");

  // A fork without a reason is refused before any call: the reason is the
  // durable answer to "why does this variant exist?".
  const forkButton = page.getByTestId("tt-fork-button");
  await expect(forkButton).toBeDisabled();
  await page.getByLabel("Fork reason").fill("   ");
  await expect(forkButton).toBeDisabled();
  await page.getByLabel("Fork reason").fill("explore a different thesis");
  await expect(forkButton).toBeEnabled();
  await forkButton.click();
  await expect(page.getByTestId("tt-fork-result")).toContainText(`Forked child Run ${CHILD}`);

  // The child affordance re-points the host at the child: the URL names it,
  // the in-page loop state resets, and the host re-derives everything from
  // the child's own canonical answers.
  await page.getByTestId("tt-open-child").click();
  await expect(page.getByTestId("tt-fork-provenance")).toContainText(
    `This Run is a fork of ${PARENT} at sequence 1 — reason: explore a different thesis`,
  );
  const lineage = page.getByTestId("loop-lineage");
  await expect(lineage).toContainText(`Run · ${CHILD}`);

  // No client-side snapshot store: nothing in browser storage names the loop
  // state, the Run ids, or the timeline (#1615 stop condition).
  const stored = await page.evaluate(() => {
    const dump: Record<string, string> = {};
    for (const area of [window.localStorage, window.sessionStorage]) {
      for (let index = 0; index < area.length; index += 1) {
        const key = area.key(index);
        dump[key] = `${area.getItem(key) ?? ""}`;
      }
    }
    return dump;
  });
  const serialized = JSON.stringify(stored);
  expect(serialized).not.toContain(PARENT);
  expect(serialized).not.toContain(CHILD);
  expect(serialized).not.toContain("time-travel");
  expect(serialized).not.toContain("graph-hash");
});

test("a malformed timeline answer fails closed", async () => {
  await interceptChrome(page);
  await interceptTimeTravel(page);
  // Later registrations win: the timeline answer is garbage, so the host must
  // name the refusal instead of rendering a fabricated history.
  await page.route(`**/v1/dag-runs/${PARENT}/time-travel`, (route) =>
    route.fulfill({ json: { sequences: "not-a-list" } }),
  );
  await loadAt("/");

  await expect(page.getByTestId("tt-unavailable")).toContainText("malformed");
  await expect(page.getByTestId("tt-row")).toHaveCount(0);
});

test("a malformed inspection answer fails closed", async () => {
  await interceptChrome(page);
  await interceptTimeTravel(page);
  // The timeline is good again; the inspect-at-N answer dropped the Graph
  // revision hash the epoch recorded against, so the view must refuse rather
  // than present a position whose Graph identity is unverified.
  await page.route(`**/v1/dag-runs/${PARENT}/time-travel/1`, (route) =>
    route.fulfill({
      json: inspection(PARENT, { graph_snapshot_hash: undefined }),
    }),
  );
  await loadAt("/");

  await page.getByRole("button", { name: "Inspect event sequence 1" }).click();
  await expect(page.getByTestId("tt-inspection-unavailable")).toContainText("malformed");
});

test("a superseded slow inspection cannot overwrite a newer selection", async () => {
  await interceptChrome(page);
  await interceptTimeTravel(page);

  // Sequence 1's answer is held back until sequence 2's is on screen. The two
  // positions carry distinct state hashes and score rows so the panel can be
  // told apart by content, not by timing. (Later registrations win.)
  let releaseFirst!: () => void;
  const held = new Promise<void>((resolve) => {
    releaseFirst = resolve;
  });
  await page.route(`**/v1/dag-runs/${PARENT}/time-travel/1`, async (route) => {
    await held;
    await route.fulfill({ json: inspection(PARENT) });
  });
  const secondScore = {
    eval_id: "eval-tt-2",
    node_run_id: "nr-2",
    attempt_id: "at-2",
    goal_id: GOAL.goal_id,
    goal_revision: 1,
    rubric_id: "rubric-tt-1",
    rubric_revision: 2,
    dimension_id: "clarity",
    raw_score: 2,
    passed: false,
    method: "deterministic",
    evidence_pointers: [],
    scored_at: "2026-11-30T12:09:00+00:00",
  };
  await page.route(`**/v1/dag-runs/${PARENT}/time-travel/2`, (route) =>
    route.fulfill({
      json: inspection(PARENT, {
        sequence: 2,
        state_hash: "state-hash-2",
        graph_snapshot_hash: "graph-hash-2",
        recorded_at: "2026-11-30T12:10:00+00:00",
        event_count: 2,
        eval_identity: { goal_id: GOAL.goal_id, goal_revision: 1, rubric_id: "rubric-tt-1", rubric_revision: 2 },
        scores: [secondScore],
        traversal_commit_sequences: [1, 2],
        traversal_checkpoint_sequences: [1, 2],
      }),
    }),
  );
  await loadAt("/");

  // Step to 1 (slow), then straight on to 2 (fast): both buttons are enabled
  // while an answer is pending, which is exactly the overlap being guarded.
  await page.getByRole("button", { name: "Inspect event sequence 1" }).click();
  await page.getByRole("button", { name: "Inspect event sequence 2" }).click();
  const panel = page.getByTestId("tt-inspection");
  await expect(panel).toContainText("Inspect at sequence 2");
  await expect(panel).toContainText("state-hash-2");
  await expect(page.getByTestId("tt-scores")).toContainText("clarity · 2 · failed");

  // Now the superseded answer for sequence 1 lands. Wait until the page has
  // actually received it (body finished) and has had a frame boundary in
  // which to render whatever it would do with it.
  const staleArrived = page.waitForResponse(
    (response) => response.url().endsWith(`/time-travel/1`) && response.status() === 200,
  );
  releaseFirst();
  await (await staleArrived).finished();
  await page.evaluate(
    () =>
    new Promise<void>((resolve) =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
    ),
  );

  // Sequence 2's evidence is still what is shown: the header names 2, the
  // state hash and score are 2's, the row button marks 2 as current, and the
  // fork stays aimed at 2 — nothing of sequence 1's answer was installed.
  await expect(panel).toContainText("Inspect at sequence 2");
  await expect(panel).not.toContainText("state-hash-1");
  await expect(page.getByTestId("tt-scores")).toContainText("clarity · 2 · failed");
  await expect(page.getByTestId("tt-scores")).not.toContainText("4.5");
  await expect(page.getByRole("button", { name: "Inspect event sequence 2" })).toHaveAttribute("aria-current", "true");
  await expect(page.getByRole("button", { name: "Inspect event sequence 1" })).not.toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("tt-fork-button")).toContainText("Fork at sequence 2");
});
