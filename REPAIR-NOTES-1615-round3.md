# REPAIR-NOTES-1615-round3 — verifier-findings repair at 2cf1d7e1c (merge of origin/develop fc6c12461)

Round for issue #1615 (M7-A16 Design Studio time-travel), dispatched after the
round-3 verification returned NEEDS-REPAIR with five in-tree defects. Starting
head `55cf2d95dd2e` (branch `auto-1615`, PR #2638); the branch was behind
origin/develop by one commit, so the round opened by merging `fc6c12461`
(M1-A4 Template→Object provenance) — clean merge, no conflicts, committed as
`2cf1d7e1c`. All work below is on top of that merge.

## What this round fixed (verifier findings 1–5, plus the epoch nit)

1. **Read authorization on the two GET surfaces (finding 1).**
   `services/dag_run_time_travel.py` gained `_attributed_canonical_run`: the
   projection row's `canonical_run_id` is now attributed before the durable
   spine is opened on ANY surface — the scoped reader must admit the caller to
   the canonical Run AND the Run must be filed in the detail's own Workspace
   (the read-side twin of the fork's mutation-gate check, the invariant
   `routes/eval_judge.py` states). Degraded mode: the embedded Run store stands
   in for the reader with the same attribution requirement; with neither wired,
   reads refuse (404) rather than serve an unattributed timeline — the previous
   "reads keep answering with only the Graph store" behavior was the leak.
   `time_travel_inspection` reuses the attributed Run instead of a second
   unscoped `get_run`; `list_eval_scores` stays on the Run store behind the
   attribution (no scoped score reader exists — commented).
   Tests: the cross-workspace test now refuses the fork AND both GETs
   (renamed `..._cannot_delegate_a_fork_or_a_read`); new fail-closed tests for
   an authority layer that ERRORS while resolving (reader or embedded store)
   and for a link resolving to nothing; a degraded inspection with no Run
   store answers the state with honestly empty eval evidence.
2. **`tt-open-child` was inert in the in-page loop flow (finding 2).**
   `DesignStudio.tsx` derives `loopRunId` from the URL first when `?run=`
   names a Run different from the opened loop trio (`openLoop?.run.run_id`
   no longer shadows the URL); minting a new loop clears a stale deep link
   (replace-navigation). No setState-in-effect (would add new eslint warning
   debt; the lint gate fails on new warnings), no new state.
3. **Runtime coverage for the client time-travel layer (finding 3).** New
   Playwright spec `tests/e2e/design-studio-time-travel.spec.ts` (the suite
   ci.yml's `hive-conductor-e2e-ui` job runs; ephemeral-harness pattern like
   `rich-tooltip-keyboard.spec.ts` — esbuild-bundled shipped
   `DesignStudio.tsx`, no backend, every endpoint fulfilled with the shapes
   the routes suite pins): executes parseTimeTravelTimeline /
   parseTimeTravelInspection / deriveTimeTravelRows / forkReasonPayload and
   the stepTo/fork wiring through the real page; pins the epoch rows + the
   first-class fence row placed from disclosed timestamps; blank-reason fork
   refusal before any call; fork POST carrying the reason; the child
   affordance re-pointing the host at the child; malformed timeline and
   inspection answers failing closed; and no loop state in browser storage.
   Registered in `tests/e2e/README.md`.
4. **AC1's production path is now tested (finding 4).** New routes test runs
   all three surfaces over `_canonical_only_detail` (the inspection seam's
   canonical fallback) with NO projection row — what a #795/#989 proof Run
   actually gets.
5. **Inventory note prose drift (finding 5).** The note now records the real
   counts (+19 behavioral routes tests, nine degenerate-path tests — was
   "+15"/"Six" listing seven), documents the attribution rule and the e2e
   spec; front matter re-recorded to +25/+3 via hand edit, gate verified.
6. **Epoch Graph revision (nit).** The client `TimeTravelEpoch` and
   `TimeTravelInspection` now require `graph_snapshot_hash` (the backend
   always emitted it): a timeline/inspection whose Graph revision is missing
   fails closed instead of rendering positions that could quietly diverge
   from the Graph the inspection would load.

## Regression proofs (each new behavioral test shown failing first)

- Cross-linked-row GET refusal: `DID NOT RAISE HTTPException` at the timeline
  GET before the fix; 404 after (routes suite run, firsthand).
- Child-affordance spec: temporarily restored the pre-fix
  `openLoop?.run.run_id ?? searchParams.get("run")` wiring (both the effect
  variant and the derivation variant were checked) — the spec failed at
  `tt-fork-provenance` both times; passes with the shipped fix.

## Validation evidence (all run firsthand at 2cf1d7e1c + working tree)

- `coverage run --branch --source=packages/hive-conductor/backend -m pytest
  packages/hive-conductor/backend/tests --timeout=30 -q`: **4799 passed,
  120 skipped** (CI's hive producer argv; +3 tests vs the prior head's 4796).
- `coverage run --append --branch --source=packages/maistro-core/src -m pytest
  packages/maistro-core/tests/graph/durable_runs -q`: **858 passed, 76
  skipped, 4 xfailed**.
- `check-diff-coverage.py /tmp/tt1615-coverage.xml --base fc6c12461`: **exit 0**
  — 4 measured changed files ≥ 90% lines / 80% branch arcs; 3 test files
  exempt by declaration.
- `ruff check .` / `ruff format --check .`: clean (7588 files).
- `check-suite-inventory.py`: ok, 21 suites match (+25/+3 note).
- `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'`: exit 0, 1210 → 1210 (no ledger edit needed).
- `check-shipped-surface-truth.py`, `check-test-duplicates.py`,
  `check-frontend-api-routes.py` (194 sites → 265 routes),
  `check-frontend-accessibility.py`, `check-frontend-typed-client.py` (none
  new): all exit 0.
- hive frontend `npm run lint` (exit 0 — no new warning debt) and
  `tsc -p tsconfig.json --noEmit`: clean.
- `mypy` over core/server/turing/canvas/bootstrap/registry/ext-sdk src:
  Success, no issues in 986 source files.
- New e2e spec: **3 passed** locally (Playwright 1.65.1 + the suite's own
  `npm ci` node_modules; `E2E_SRC_ROOT`/`E2E_NODE_PATHS` per the harness
  pattern). The sibling ephemeral spec (`rich-tooltip-keyboard`, 4 passed)
  was run first to validate the harness path.

## Acceptance criteria disposition (issue #1615)

- **AC1** (Studio opens the #795/#989 proof Run and steps to an earlier
  sequence) — backend proven by the executed proof-run test AND now by the
  canonical-fallback test (the path a proof Run actually takes); the Studio
  runtime half is executed by the new Playwright spec (timeline render +
  stepTo against the exact route shapes). Hosted `hive-conductor-e2e-ui` run
  remains the integration gate.
- **AC2** (Fork uses #1612; no client-side snapshot store) — proven as before,
  now with runtime browser evidence (fork POST observed, storage asserted
  empty of loop state).
- **AC3** (why did this variant win — timeline + eval-on-Run, no sidecar) —
  proven by the executed proof-run test, unchanged.
- **AC4** (PR is `feat/m7-a16-studio-time-travel` off develop) — still NOT
  met in GitHub terms: PR #2638's head branch is `auto-1615` (base develop
  ✓, now synced to fc6c12461). Renaming/re-targeting is a GitHub mutation
  this lane is prohibited from performing — integration-handoff action.

## Residual risks / handoff

- Hosted CI on this head (Coverage combine, Mutation gate,
  hive-conductor-e2e-ui, container scans) unobserved — dispatch showed the
  prior head's checks queued/in_progress; re-observe on the fresh push.
- The sibling SPA specs (design-studio-loop-host / -loop-start /
  -keyboard / -truthfulness) need the live stack and were not run locally;
  static review says the URL-precedence change cannot affect them (they
  navigate without a `?run` param or with listings 404), and the new spec
  executes the changed derivation end-to-end.
- mypy ran over the 7 package src trees this branch's merge touches (CI's
  argv also lists `packages/maistro-factory`-era additions beyond these;
  those packages are untouched by this branch and green on develop).
