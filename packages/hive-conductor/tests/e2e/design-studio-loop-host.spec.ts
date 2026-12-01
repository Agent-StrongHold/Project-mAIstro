// M7-A10 (#986): the Design Studio loop host — spine, Rubric lock, scoreboard,
// fence bar, lineage, and pack viewers — projected from canonical evidence
// only. This spec lives in tests/e2e — the Playwright suite ci.yml's
// hive-conductor-e2e-ui job actually runs — next to the other Design Studio
// specs (design-studio-loop-start, design-studio-truthfulness,
// design-studio-keyboard), not a second app suite. It follows this suite's
// established route-fulfillment pattern (cli-page.spec.ts, the loop-start
// sibling): login through the real session helpers first, then fulfill each
// canonical endpoint exactly as the backend answers, so the assertions below
// pin the contract between the chrome and the canonical APIs —
//
//   GET  /v1/dag-runs/{run_id}   the shared inspection seam (Run + NodeRun +
//                               Attempt execution evidence, goal_context)
//   GET  /v1/hitl/pending        the waiting-NodeRun door (#794); the pause
//                               payload is what discloses the fence
//   POST /v1/hitl/{run}/{node}/answer  the fence settlement path
//   GET  /v1/design/packs        the #793 pack selector listing
//
// What the assertions buy: chrome is present only while Run evidence is
// present (a 404 detail answers with the unavailable state, never a
// fabricated spine); the fence verbs exist only against waiting NodeRun
// evidence; accept is answerable only when the disclosed evidence carries its
// re-evaluation Attempt; and unknown pack artifact kinds fail closed.
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { loginAsPM, setupIfNeeded } from "./session";

// The sibling Design Studio specs share one authenticated context: the CI
// browser is cookieless, so everything the shell needs beyond these routes
// (whoami, workspaces, health) hits the live backend with the real session
// cookie, while the loop surfaces under test are fulfilled deterministically.
test.describe.configure({ mode: "serial" });

let context: BrowserContext;
let page: Page;

test.beforeAll(async ({ browser }) => {
  context = await browser.newContext({ baseURL: test.info().project.use.baseURL });
  // OnboardingGate covers authenticated pages with a modal otherwise — the
  // same reason cli-page.spec.ts and the loop-start sibling set this key.
  await context.addInitScript(() => {
    window.localStorage.setItem("hive_onboarded", "1");
  });
  page = await context.newPage();
  await setupIfNeeded(page);
  await loginAsPM(page);
});

test.afterAll(async () => {
  await context.close();
});

const RUN_ID = "run-loop-e2e-1";

const PACKS = [
  { pack_id: "product", name: "Product Pack", summary: "Positioning, audience, artifact plan.", execute_backends: ["builders", "canvas"], artifact_kinds: ["product_spec", "poster"] },
  { pack_id: "game", name: "Game Pack", summary: "Verbs and loops explored before produce.", execute_backends: ["builders"], artifact_kinds: ["game_loop"] },
  { pack_id: "book", name: "Book Pack", summary: "Thesis and outline explored before produce.", execute_backends: ["text_artifact_tree"], artifact_kinds: ["book_pages"] },
];

/** The product_spec the execute node emitted (the #985 judged payload shape). */
const PRODUCT_SPEC_ARTIFACT = {
  artifact_kind: "product_spec",
  job: "Keep one hydration promise on a single-SKU store page",
  metrics: ["Return rate under 2% in the first 30 days"],
  surfaces: ["store"],
  non_goals: ["No marketplace listings"],
  claims: [{ text: "Holds 40% more than the leading brand", evidence: null }],
};

function nodeRun(overrides: Record<string, unknown>): Record<string, unknown> {
  return {
    node_run_id: "nr-x",
    node_id: "explore.positioning",
    ordinal: 0,
    status: "completed",
    started_at: null,
    finished_at: null,
    result: null,
    error: null,
    attempts: [],
    ...overrides,
  };
}

function runDetail(overrides: Record<string, unknown>): Record<string, unknown> {
  return {
    id: RUN_ID,
    canonical_run_id: RUN_ID,
    user_id: "e2e-user",
    dag_id: "pack.product",
    status: "paused",
    result: null,
    error: null,
    workspace_id: "ws-1",
    project_id: "proj-1",
    started_at: 1796095200,
    finished_at: null,
    event_count: 0,
    node_states: {},
    events: [],
    goal_context: { goal_id: "goal-loop-1", goal_revision: "1" },
    node_runs: [],
    ...overrides,
  };
}

/** The evaluate fence pause — the #794 waiting NodeRun evidence. */
function evaluateFencePayload(): Record<string, unknown> {
  return {
    paused_reason: "awaiting_human_review",
    fence_point: "evaluate.accept",
    rubric_id: "rubric-loop-1",
    rubric_revision: 1,
    goal_id: "goal-loop-1",
    goal_revision: 1,
    failed_dimensions: ["authority"],
    decision_request: "park | redirect_rubric | redirect_brief | accept",
  };
}

const EVALUATE_FENCE = {
  run_id: RUN_ID,
  node_id: "evaluate.rubric",
  project_id: "proj-1",
  payload: evaluateFencePayload(),
  paused_at: "2026-11-30T12:00:00+00:00",
};

const REFINE_FENCE = {
  run_id: RUN_ID,
  node_id: "refine.revise",
  project_id: "proj-1",
  payload: {
    paused_reason: "awaiting_human_review",
    fence_point: "evaluate.accept",
    proposal: "accept",
    artifact: PRODUCT_SPEC_ARTIFACT,
    rubric_id: "rubric-loop-1",
    rubric_revision: 2,
    // The accept below overrides this still-failing gate, so the recorded
    // rationale the fence contract demands is exercised end to end.
    failed_dimensions: ["cadence"],
  },
  paused_at: "2026-11-30T12:30:00+00:00",
};

/** The in-loop Run whose evaluate node is parked on the fence. */
const PARKED_RUN = runDetail({
  node_runs: [
    nodeRun({ node_run_id: "nr-explore-1", node_id: "explore.positioning", ordinal: 0, status: "completed" }),
    nodeRun({
      node_run_id: "nr-execute-1",
      node_id: "execute.produce",
      ordinal: 1,
      status: "completed",
      result: { payload: { artifact: PRODUCT_SPEC_ARTIFACT } },
      attempts: [
        { attempt_id: "at-execute-1", ordinal: 0, status: "completed", runtime_id: "rt-1", executor_id: "ex-1", started_at: null, finished_at: null, result: null, error: null, cancellation_cause: null },
      ],
    }),
    nodeRun({ node_run_id: "nr-evaluate-1", node_id: "evaluate.rubric", ordinal: 2, status: "paused" }),
  ],
});

/** The loop tail: refine proposed acceptance, its re-evaluation completed. */
const REFINE_RUN = runDetail({
  node_runs: [
    nodeRun({ node_run_id: "nr-explore-1", node_id: "explore.positioning", ordinal: 0, status: "completed" }),
    nodeRun({
      node_run_id: "nr-refine-1",
      node_id: "refine.revise",
      ordinal: 1,
      status: "paused",
      attempts: [
        { attempt_id: "at-reeval-1", ordinal: 1, status: "completed", runtime_id: "rt-1", executor_id: "ex-1", started_at: null, finished_at: null, result: { success: true, status: "paused", output: null, metadata: { re_evaluated: true, rubric_id: "rubric-loop-1", rubric_revision: 2 } }, error: null, cancellation_cause: null },
      ],
    }),
  ],
});

async function interceptChrome(target: Page): Promise<void> {
  await target.route("**/v1/design/skills", (route) => route.fulfill({ json: [] }));
  await target.route("**/v1/design/systems", (route) => route.fulfill({ json: { systems: [], catalog: { available: true, cause: null, count: 0 }, ready: true, cause: null } }));
  await target.route("**/v1/design/projects", (route) => route.fulfill({ json: [] }));
  await target.route("**/v1/design/packs", (route) => route.fulfill({ json: PACKS }));
  // The #988 loop-mint surfaces are not mounted at this base; their absence is
  // the honest disabled cause the loop-start section shows. The loop host
  // works off the ?run= deep link into the inspection seam instead.
  await target.route(/\/v1\/(goals|creative-briefs|runs)(\?.*)?$/, (route) => route.fulfill({ status: 404, json: { detail: "not found" } }));
}

test.describe("Design Studio loop host (M7-A10)", () => {
  test("spine, Rubric, scoreboard, and lineage render from canonical Run evidence and the waiting fence", async () => {
    await interceptChrome(page);
    await page.route(`**/v1/dag-runs/${RUN_ID}`, (route) => route.fulfill({ json: PARKED_RUN }));
    await page.route("**/v1/hitl/pending", (route) => route.fulfill({ json: [EVALUATE_FENCE] }));

    await page.goto(`/design-studio?run=${RUN_ID}`);

    const host = page.getByTestId("loop-host");
    await expect(host).toBeVisible();

    // Spine: the phases come from NodeRun evidence; the Run is parked on the
    // evaluate fence, so evaluate shows the parked state with its node run.
    const spine = page.getByTestId("loop-spine");
    await expect(spine).toBeVisible();
    await expect(spine.locator('[data-spine-phase="explore"]')).toHaveAttribute("data-spine-state", "done");
    await expect(spine.locator('[data-spine-phase="execute"]')).toHaveAttribute("data-spine-state", "done");
    await expect(spine.locator('[data-spine-phase="evaluate"]')).toHaveAttribute("data-spine-state", "parked");
    await expect(spine.locator('[data-spine-phase="refine"]')).toHaveAttribute("data-spine-state", "pending");
    await expect(spine.locator('[data-spine-phase="parked"]')).toHaveAttribute("data-spine-state", "parked");
    await expect(spine.locator('[data-spine-phase="evaluate"]')).toHaveAttribute("aria-current", "step");

    // Rubric panel: identity and failed dimensions exactly as the fence
    // payload disclosed them — never pack catalog defaults.
    await expect(page.getByTestId("rubric-identity")).toContainText("rubric rubric-loop-1");
    await expect(page.getByTestId("rubric-identity")).toContainText("revision 1");
    await expect(page.getByTestId("rubric-failed-dimensions")).toContainText("authority");

    // Scoreboard: the fence's failed-dimension evidence, and the honest cause
    // that per-dimension RunEvalScore reads are not mounted at this base.
    await expect(page.locator('[data-scoreboard-failed="authority"]')).toContainText("rubric revision 1");
    await expect(page.getByTestId("loop-scoreboard")).toContainText("RunEvalScore");

    // Lineage: Attempt → NodeRun → Run → Graph → Rubric → Goal, each an id a
    // canonical response disclosed.
    const lineage = page.getByTestId("loop-lineage");
    await expect(lineage).toContainText("Attempt 0");
    await expect(lineage).toContainText("at-execute-1");
    await expect(lineage).toContainText("NodeRun 1");
    await expect(lineage).toContainText("nr-execute-1");
    await expect(lineage).toContainText(`Run · ${RUN_ID}`);
    await expect(lineage).toContainText("Graph · pack.product");
    await expect(lineage).toContainText("Rubric revision · rubric-loop-1 @ r1");
    await expect(lineage).toContainText("Goal revision · goal-loop-1 @ r1");

    // Pack viewer: the disclosed product_spec renders its fields; the
    // unevidenced claim is shown as exactly that.
    const viewer = page.getByTestId("pack-viewer-product_spec");
    await expect(viewer).toContainText("Keep one hydration promise on a single-SKU store page");
    await expect(viewer).toContainText("Return rate under 2% in the first 30 days");
    await expect(viewer).toContainText("no evidence cited");
  });

  test("fence verbs exist only against waiting NodeRun evidence and settle through the #794 answer path", async () => {
    await interceptChrome(page);
    await page.route(`**/v1/dag-runs/${RUN_ID}`, (route) => route.fulfill({ json: PARKED_RUN }));
    await page.route("**/v1/hitl/pending", (route) => route.fulfill({ json: [EVALUATE_FENCE] }));

    await page.goto(`/design-studio?run=${RUN_ID}`);
    const bar = page.getByTestId("fence-bar");
    await expect(bar).toBeVisible();

    // The fence's decision_request discloses all four verbs; at this base
    // park (decision ledger) and the redirects (revision mints) have no
    // mounted canonical prerequisite, so they are disabled with their cause —
    // a UI-only click is impossible on this path.
    const park = bar.locator('[data-fence-verb="park"] button');
    const redirect = bar.locator('[data-fence-verb="redirect_rubric"] button');
    await expect(park).toBeDisabled();
    await expect(redirect).toBeDisabled();
    await expect(bar.locator('[data-fence-verb="park"]')).toContainText("decision ledger");
    await expect(bar.locator('[data-fence-verb="redirect_rubric"]')).toContainText("mint");

    // Accept on the evaluate fence has no disclosed accept proposal, so it
    // stays disabled too — even though the evidence shows a failing gate.
    const accept = bar.locator('[data-fence-verb="accept"] button');
    await expect(accept).toBeDisabled();
    await expect(bar.locator('[data-fence-verb="accept"]')).toContainText("accept proposal");

    // With the refine fence — proposal disclosed AND a completed re-evaluation
    // Attempt in the run evidence — accept is answerable and its POST lands on
    // the waiting-NodeRun door citing exactly that Attempt. The pending page
    // is swapped to empty before the click so the post-answer reload sees the
    // pause consumed.
    let answerBody: Record<string, unknown> | null = null;
    await page.route(/\/v1\/hitl\/[^/]+\/[^/]+\/answer$/, async (route) => {
      answerBody = JSON.parse(route.request().postData() ?? "{}") as Record<string, unknown>;
      await route.fulfill({ json: { run_id: RUN_ID, node_id: "refine.revise", run_status: "running", still_pending: [] } });
    });
    await page.route(`**/v1/dag-runs/${RUN_ID}`, (route) => route.fulfill({ json: REFINE_RUN }));
    await page.route("**/v1/hitl/pending", (route) => route.fulfill({ json: [REFINE_FENCE] }));

    await page.goto(`/design-studio?run=${RUN_ID}`);
    const refineBar = page.getByTestId("fence-bar");
    await expect(refineBar).toBeVisible();
    const refineAccept = refineBar.locator('[data-fence-verb="accept"] button');
    await expect(refineAccept).toBeEnabled();
    await page.route("**/v1/hitl/pending", (route) => route.fulfill({ json: [] }));
    await page.getByLabel("Accept rationale").fill("re-evaluation passed the redirected rubric");
    await refineAccept.click();

    expect(answerBody).not.toBeNull();
    expect(answerBody?.decision).toBe("accept");
    expect(answerBody?.rubric_id).toBe("rubric-loop-1");
    expect(answerBody?.rubric_revision).toBe(2);
    expect(answerBody?.re_eval_attempt_id).toBe("at-reeval-1");
    expect(answerBody?.reason).toBe("re-evaluation passed the redirected rubric");

    // The answer consumed the pause: the reload shows no waiting fence.
    await expect(page.getByTestId("fence-none")).toContainText("No waiting fence is disclosed on this Run");
  });

  test("without Run evidence the host renders no spine, rubric, scoreboard, or fence", async () => {
    await interceptChrome(page);
    await page.route(`**/v1/dag-runs/${RUN_ID}`, (route) => route.fulfill({ status: 404, json: { detail: "run not found" } }));
    await page.route("**/v1/hitl/pending", (route) => route.fulfill({ json: [] }));

    await page.goto(`/design-studio?run=${RUN_ID}`);

    await expect(page.getByTestId("loop-host-unavailable")).toBeVisible();
    await expect(page.getByTestId("loop-host-unavailable")).toContainText("run not found");
    await expect(page.getByTestId("loop-spine")).toHaveCount(0);
    await expect(page.getByTestId("loop-rubric")).toHaveCount(0);
    await expect(page.getByTestId("loop-scoreboard")).toHaveCount(0);
    await expect(page.getByTestId("loop-fence")).toHaveCount(0);
  });

  test("unknown pack artifact kinds fail closed instead of rendering a canvas", async () => {
    await interceptChrome(page);
    const unknownKindRun = runDetail({
      status: "completed",
      node_runs: [
        nodeRun({
          node_run_id: "nr-execute-1",
          node_id: "execute.produce",
          ordinal: 0,
          status: "completed",
          result: { payload: { artifact: { artifact_kind: "logo_flyer", data: "whatever" } } },
        }),
      ],
    });
    await page.route(`**/v1/dag-runs/${RUN_ID}`, (route) => route.fulfill({ json: unknownKindRun }));
    await page.route("**/v1/hitl/pending", (route) => route.fulfill({ json: [] }));

    await page.goto(`/design-studio?run=${RUN_ID}`);
    await expect(page.getByTestId("pack-viewer-fail-closed")).toContainText("logo_flyer");
    await expect(page.getByTestId("pack-viewer-fail-closed")).toContainText("fail closed");
  });

  test("book_pages spreads render ordered through the sanitized visual boundary; malformed pages fail closed", async () => {
    await interceptChrome(page);
    const bookRun = runDetail({
      dag_id: "pack.book",
      status: "completed",
      node_runs: [
        nodeRun({
          node_run_id: "nr-execute-1",
          node_id: "execute.produce",
          ordinal: 0,
          status: "completed",
          result: {
            payload: {
              artifact: {
                artifact_kind: "book_pages",
                spreads: [
                  { n: 1, text: "Small bear wakes.", art: "<b>dawn sketch</b>", turn: true },
                  { n: 2, text: "Bear walks downhill.", art: "hillside pencil note", turn: false },
                ],
              },
            },
          },
        }),
      ],
    });
    await page.route(`**/v1/dag-runs/${RUN_ID}`, (route) => route.fulfill({ json: bookRun }));
    await page.route("**/v1/hitl/pending", (route) => route.fulfill({ json: [] }));

    await page.goto(`/design-studio?run=${RUN_ID}`);
    const viewer = page.getByTestId("pack-viewer-book_pages");
    await expect(viewer).toContainText("spread 1");
    await expect(viewer).toContainText("page-turn beat");
    await expect(viewer).toContainText("Small bear wakes.");
    await expect(viewer.getByLabel("Art for spread 1")).toContainText("dawn sketch");

    // Ordered 1..N is a contract: a payload with a gap or repeat is malformed
    // and fails closed, never a shuffled or blank read-aloud.
    const malformedRun = runDetail({
      dag_id: "pack.book",
      status: "completed",
      node_runs: [
        nodeRun({
          node_run_id: "nr-execute-1",
          node_id: "execute.produce",
          ordinal: 0,
          status: "completed",
          result: {
            payload: {
              artifact: {
                artifact_kind: "book_pages",
                spreads: [
                  { n: 1, text: "Small bear wakes.", art: "dawn sketch", turn: false },
                  { n: 3, text: "Bear is home.", art: "night sketch", turn: false },
                ],
              },
            },
          },
        }),
      ],
    });
    await page.route(`**/v1/dag-runs/${RUN_ID}`, (route) => route.fulfill({ json: malformedRun }));
    await page.goto(`/design-studio?run=${RUN_ID}`);
    await expect(page.getByTestId("pack-viewer-fail-closed")).toContainText("ordered spreads numbered 1..N");
  });

  test("a refresh re-derives the loop identities from the APIs — nothing is restored from browser storage", async () => {
    await interceptChrome(page);
    await page.route(`**/v1/dag-runs/${RUN_ID}`, (route) => route.fulfill({ json: PARKED_RUN }));
    await page.route("**/v1/hitl/pending", (route) => route.fulfill({ json: [EVALUATE_FENCE] }));

    await page.goto(`/design-studio?run=${RUN_ID}`);
    await expect(page.getByTestId("loop-host-run-id")).toContainText(RUN_ID);

    await page.reload();
    await expect(page.getByTestId("loop-host-run-id")).toContainText(RUN_ID);
    await expect(page.getByTestId("rubric-identity")).toContainText("rubric-loop-1");
    await expect(page.getByTestId("fence-bar")).toBeVisible();
  });
});
