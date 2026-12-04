---
inventory-delta:
  packages/hive-conductor/backend/tests: 0
---

# #2555 — first production extraction: Goal Run history

This is a partial implementation, **not issue acceptance**. Earlier attempts
produced an inventory and repeated verification notes but no runtime component.
This slice extracts `GoalRunInspector` from the shipped `Goals.tsx` detail view.
It supersedes no route, store or retirement-ledger entry.

## Boundary and reconciliation

The inspector accepts the generated OpenAPI `GoalView` and an `onOpenRun`
callback. Fetching, Workspace selection, URL selection, the canonical Goal
outcome banner and navigation remain in the existing page. The inspector has
no Router, API client, mutation, Goal/Run store, or registration authority.
This follows the canonical ontology's distinction between Goal outcome and Run
evidence and ADR-091626-ba4f's existing tokens and 12px floor. Proposed
ADR-070426-3a1f is not treated as an accepted composition protocol.

The frozen dispatch snapshot (2026-12-03T23:11:39Z) reports #2551–#2554 open.
This component does not pretend to implement their contract, registry, Project
host or persistence. It is reusable presentation for later registration, not
an alternative runtime. Evolve, RSI, Deck, credentials and their security
boundaries are untouched.

## Executed evidence

- `npm --prefix packages/hive-conductor/frontend ci`: installed, zero
  vulnerabilities (npm engine-version warning from an existing dependency).
- `npm --prefix packages/hive-conductor/frontend run build`: passed.
- `packages/hive-conductor/frontend/node_modules/.bin/playwright test --config
  packages/hive-conductor/frontend/playwright.config.ts goal-inspector.spec.ts`:
  **4 passed**. The spec manages its own Vite server on an assigned local port;
  no backend, authenticated deployment or test-only production route is needed.
- The browser tests import the actual component and the shipped Goals page,
  not a duplicate renderer. They prove two independent host callbacks for one
  canonical Run, keyboard activation, literal hostile provenance/error text,
  exact revision/status/parent identity, disclosure without navigation, honest
  empty history and replacement of old props. The page integration test mocks
  the canonical Workspace Goal GET at the network boundary and checks that a
  completed Run does not become a Goal verdict and opens the existing Run URL.
- Mutation check: temporarily passing `run.dag_id` instead of `run.run_id`
  made the two-host test fail with `legacy-dag` vs `run-canonical` for both
  callbacks. The mutation was reversed before final validation.
- `uv run pytest packages/hive-conductor/backend/tests/test_goal_inspection.py
  -x -q`: **36 passed** (existing suite, no new pytest identities).
- `uv run ruff check .` and `uv run ruff format --check .`: passed.
- `check-frontend-typed-client.py`, `check-frontend-api-routes.py`,
  `check-frontend-accessibility.py`, `check-workspace-retirement.py`,
  `check-suite-inventory.py --suite packages/hive-conductor/backend/tests`,
  `check-backlog-consistency.py` and `verify-monorepo-layout.sh`: passed.
  Inventory: 4,932 backend identities unchanged; the four new browser tests are
  outside the pytest counter. The explicit zero delta above documents that.
- No driver `check-*.log` files were supplied in this job directory; validations
  above were run locally rather than inferred from previous notes.

## CI-repair round (job 360e8177, head 9cc79c837a76)

The merge-queue evaluation at this head failed `test` and
`hive-conductor-e2e-ui` (`integration-scope` only red through the latter).
Both failures traced to this extraction, and both were repaired and re-proven
against the CI job's exact steps:

- `test` red step: `npm run lint` exited 1 on **stale baseline** entries —
  `accessibility-baseline.json` still allowed one each of
  `src/pages/Goals.tsx:jsx-a11y/click-events-have-key-events` and
  `src/pages/Goals.tsx:jsx-a11y/no-noninteractive-element-interactions`,
  findings the extraction itself removed. Per the lint ratchet's own contract
  ("a decrease must be recorded in the same PR"), the two cleared allowances
  were deleted; no entry was added, raised, suppressed or renewed, and
  `expires`/`owner` are untouched. `npm run lint` now exits 0.
- `hive-conductor-e2e-ui` red step: the shipped docker Playwright spec
  `tests/e2e/goal-run-roundtrip.spec.ts` (Goal → Run → Goal round trip)
  clicked the whole run row; the extracted `GoalRunInspector` activates the
  semantic Run button instead, so the click opened nothing. The spec now
  clicks the Run button inside the row.
- Executed evidence, CI-shaped:
  - `npm run lint` (hive frontend): exit 0; keyboard control check passed.
  - `npm run build`: exit 0; `check-frontend-accessibility.py`: exit 0;
    OpenAPI `types.gen.ts` regenerated and `git diff --exit-code`: clean.
  - `RATCHET_BASE_REV=origin/develop REQUIRE_AUTH=false MAISTRO_DRY_RUN=1
    uv run pytest tests/ --ignore=tests/tools/registry -q`: **6893 passed**,
    141 skipped, exit 0 (root suite, the step the CI log excerpt showed).
  - `uv run pytest packages/hive-conductor/backend/tests -q`: **4812 passed**,
    exit 0; cross-suite leakage step `uv run pytest tests/
    packages/hive-conductor/backend/tests packages/maistro-design/tests -q
    --timeout=60`: **12570 passed**, exit 0.
  - `check-suite-inventory.py`: 21 suites match (no count moved);
    `check-test-duplicates.py`: clean; `check-vulture-baseline.py
    packages/*/src --min-confidence 60 --exclude '*/third_party/*'`:
    1208/1208 banked; `ruff check .` and `ruff format --check .`: clean.
  - `docker compose -f docker-compose.test.yml --profile test up --build
    --abort-on-container-exit --exit-code-from e2e-tests e2e-tests` against a
    live hive: **258 passed** (3.9m), exit 0, including the repaired
    `goal-run-roundtrip` Goal → Run → Goal round trip; both the hive and
    playwright images build from this tree.
- Suite inventory: no pytest identity was added or removed by this round (the
  spec edit changes a selector inside an existing test), so the zero delta in
  the front matter still holds.

## Repair round 2 (job 2f894bb1, head f1b0bf404 → develop-sync 2eb606bd9)

The merge-queue evaluation flagged `test: failure`. Hosted CI at f1b0bf404
(now completed) confirms the round-1 repair landed: `test`,
`hive-conductor-e2e-ui`, `integration-scope` and `exact-debt-ledger` all
concluded **success** with zero failed check-runs (only infra-gated skips:
object-storage MinIO, strike-ladder, durable-events). The branch was missing
develop tip 13dd8e660 (auto-75 soak-pressure repair, #2664), so the lane base
was synced locally by merging `origin/develop` (clean auto-resolve; new head
2eb606bd9), and every `test`-job leg was re-proven at that head:

- Root suite `RATCHET_BASE_REV=origin/develop REQUIRE_AUTH=false
  MAISTRO_DRY_RUN=1 uv run pytest tests/ --ignore=tests/tools/registry -q`:
  **6906 passed**, exit 0 (+13 vs round 1 — the merged soak-pressure tests).
- Other pytest legs: server **781 passed**; turing **245**; turing/backend
  **138**; ext-harness **273**; ext-sdk **147**; hive backend **4812 passed**
  — all exit 0.
- Cross-suite leakage leg `pytest tests/ packages/hive-conductor/backend/tests
  packages/maistro-design/tests -q --timeout=60`: **12583 passed**, exit 0.
- Merged sandbox tests `pytest packages/maistro-core/tests/sandbox -q`:
  238 passed, 50 skipped (their delta is banked by l80-verifier-round41.md).
- hive frontend: `npm ci` (0 vulnerabilities), `npm run lint` (keyboard
  control check passed), `npm run build`, and the #1048 OpenAPI types round
  trip: `git diff --exit-code` clean. canvas frontend: `npm run test:ci`,
  lint, build — all exit 0.
- Gates: `check-suite-inventory.py` (21 suites match, 39,236 unique
  identities), `check-test-duplicates.py`, `check-frontend-accessibility.py`,
  `ruff check .`, `ruff format --check .` — all exit 0. `quality/` untouched;
  no ledger edit in this round.

## Handoff / unresolved

- Full extraction of the remaining subsystem functions, registered actions,
  contextual persistent hosts, Agent/library discovery, authorized Project
  links and per-module retirement/browser security evidence remain unverified.
  Four fixture-driven browser tests are not server authorization or complete
  contextual parity evidence.
