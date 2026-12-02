# REPAIR-NOTES-1615-round4 — hosted-CI root-cause repair at d773050da

Round dispatched after the verify job returned NEEDS-REPAIR with the hosted
`hive-conductor-e2e-ui` failure (run 46826317886 / job 143272521531): the new
spec `tests/e2e/design-studio-time-travel.spec.ts` died at bundle time with

```
Build failed with 2 errors:
frontend/src/pages/DesignStudio.tsx:58:233 Could not resolve ../lib/designLoop
frontend/src/pages/DesignStudio.tsx:96:381 Could not resolve ../lib/designLoopHost
```

Starting head `d773050da861` (branch `auto-1615`, PR #2638), clean tree, no
develop-sync conflict this round (HEAD is already the merge of develop base
8f7cbf77c). **No product code changed in this round** — the defect was in the
CI harness image, not the feature.

## Root cause (reproduced locally, not inferred)

`docker-compose.test.yml`'s `e2e-tests` service builds
`tests/Dockerfile.playwright` with the **package root as build context**, and
the image carries an explicit frontend COPY allowlist. The time-travel spec is
the FIRST spec that esbuild-bundles the shipped `DesignStudio.tsx` from inside
the image (`SRC_ROOT` defaults to `/tests`), so esbuild resolves the page's
relative imports against the image tree. `DesignStudio.tsx` imports
`../lib/designLoop` and `../lib/designLoopHost` — both files ship with #2615,
predate this PR, are absent from PR #2638's changed-files set, and were
absent from the allowlist. Nothing in the spec's diff could have flagged them.

## What this round changed

1. **`packages/hive-conductor/tests/Dockerfile.playwright`** — two COPY lines
   (`frontend/src/lib/designLoop.ts`, `frontend/src/lib/designLoopHost.ts`)
   with a comment stating the invariant. No FROM/pin changes: image digest,
   npm pins, and `check-image-pins.py` registration untouched.
2. **`tests/test_playwright_harness_import_closure.py`** (new, +2 pytest node
   IDs in the root `tests/` suite) — holds the incident's invariant closed
   from both sides, statically, no docker needed:
   - `test_allowlisted_frontend_files_form_an_import_closed_image`: the
     repo-relative value-import closure of every allowlisted frontend file
     must itself be allowlisted, using esbuild's observable resolution
     semantics — explicitly `type`-marked imports are erased before
     resolution (so the type-only `workspacePersonas.ts` import in the
     copied `WorkspaceTabs.tsx` imposes no requirement), unmarked named
     imports are value imports (over-require is acceptable, under-require is
     not), and unresolvable specifiers fail because the image would fail the
     same way. CSS `@import` is part of the graph.
   - `test_every_spec_referenced_frontend_file_is_allowlisted`: every
     frontend file a spec references via `${SRC_ROOT}/frontend/src/...` or a
     spec-level `../../frontend/src/...` node import must be allowlisted.
3. **`docs/testing/inventory-notes/playwright-harness-import-closure.md`** —
   `inventory-delta: tests/: +2` per ADR-082526-547c.

## Regression proofs (shown failing first, firsthand)

- The closure test run **against the develop Dockerfile** (materialized from
  `git show 8f7cbf77c...:packages/hive-conductor/tests/Dockerfile.playwright`
  into /tmp, module constant pointed at it — no tree mutation) FAILS and
  names exactly `frontend/src/lib/designLoop.ts` and
  `frontend/src/lib/designLoopHost.ts` and does NOT demand
  `workspacePersonas.ts`; it PASSES after the two COPY lines.
- **End-to-end hosted-failure reproduction**: both Dockerfiles were "built"
  locally by executing every COPY line into a simulated image root (missing
  build-context files would throw, as in a real build). Running the real
  spec against the pre-fix simulation with the suite's own Playwright
  1.65.1/chromium-1255 reproduces the hosted error verbatim — same
  specifiers, same `DesignStudio.tsx` positions (58:233 / 96:381). Against
  the post-fix simulation **all 3 spec scenarios pass**
  (`3 passed (1.4s)`), exercising the parse layer, stepTo/fork wiring, and
  fail-closed malformed answers under the image-exact layout.
- Local-run pitfall discovered while doing this (recorded so future rounds
  don't chase it): running the spec with `E2E_SRC_ROOT` at the FULL repo
  package tree crashes the page with dual-react "Invalid hook call" —
  locally `frontend/node_modules` sits inside the tree, so repo modules
  resolve a second react copy, while the image has no nested node_modules
  (the allowlist copies individual files only). The image-exact simulation
  above is the faithful local layout; the full-tree layout is not.

## Validation evidence (all firsthand at d773050da + this round's edits)

- `uv run pytest tests/test_playwright_harness_import_closure.py
  tests/test_playwright_harness_version_parity.py -q`: 5 passed.
- `uv run pytest packages/maistro-core/tests/graph/durable_runs/
  test_time_travel.py -q`: 23 passed.
- `.venv/bin/python -m pytest packages/hive-conductor/backend/tests/
  test_dag_run_time_travel_routes.py
  test_design_studio_time_travel_contract.py -q`: 25 passed.
- `uv run ruff check .` / `uv run ruff format --check .`: clean (7594 files).
- `uv run python scripts/check-suite-inventory.py --suite tests/`: ok (1
  suite matches with the +2 delta note).
- `uv run python scripts/check-test-duplicates.py`: ok.
- `uv run python scripts/check-image-pins.py`: ok (12 pins across 11
  Dockerfiles, all registered).

## Acceptance criteria disposition

- **AC1 / AC2 / AC3** — unchanged from round 3, re-proven at this head by the
  23 + 25 passing backend tests above (proof-run route test, #1612-provenance
  fork, canonical-fallback surfaces, no-browser-store contract scan), plus
  now the browser-level spec passing under the image-exact layout (the exact
  operation hosted CI failed on).
- **AC4** (PR branch `feat/m7-a16-studio-time-travel` off develop) — still
  NOT met in GitHub terms: PR #2638's head branch is `auto-1615`, base
  develop ✓. Renaming is a GitHub mutation this lane is prohibited from
  performing. Remains the recorded integration-handoff action.
- **Hosted CI green** — cannot be observed from this lane (no push). The
  in-tree root cause of the `hive-conductor-e2e-ui` failure is fixed and
  reproduced/verified locally end-to-end; the next push must show the job
  green, which is the residual integration risk.

## Residual risks / handoff

- The sibling live-stack specs (design-studio-loop-host/-loop-start/
  -keyboard/-truthfulness, etc.) were not run locally (need the live stack);
  this round's changes touch only the harness image and a root tests/ file,
  so they cannot affect those specs' logic — the only way they could break
  is the same image-build path this round fixed (now gated).
- The vulture ledger was not touched (no product-code change this round;
  round 3 verified 1210 → 1210 with no edit needed).
- AC4 branch rename and the push remain with the integration handoff.
