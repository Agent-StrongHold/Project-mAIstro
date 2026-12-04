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

## Salvage round (job c98c8431, head 92ce5cd0a1, develop-sync 501a428e33)

The prior attempt left one uncommitted line; it was preserved (backed up as a
patch first) and validated rather than redone. The evidence it answers, read
from the frozen dispatch snapshot rather than inferred:

- Hosted check-runs at the exact head: **85/85** concluded `success` or
  infra-gated `skipped`; the latest `gates-ran` status is `success` (run
  47301700364). The round-2 CI repair holds at this head.
- The one hosted finding on changed code is the code-scanning `devskim`
  check-run (GitHub Advanced Security): "1 new alert — 1 note", i.e.
  [alert 4557](https://github.com/Agent-StrongHold/Project-mAIstro/security/code-scanning/4557)
  "Accessing localhost could indicate debug code, or could hinder scaling"
  (DS162092). A note is not a check failure — that check-run concluded
  `success` — but it is the only unresolved hosted remark on this diff.
- The PR diff adds exactly one loopback literal:
  `packages/hive-conductor/frontend/e2e/goal-inspector.spec.ts:35`
  (`host: "127.0.0.1", port: 0`). `frontend/e2e/*.spec.ts` is inside the
  Actions DevSkim scan scope (its ignore-globs cover `**/tests/**` and
  `*.test.ts(x)`, not this directory).

Change: a same-line `// DevSkim: ignore DS162092 until 2027-12-31` on that
line. The spec's Vite harness deliberately binds loopback on an ephemeral
port — the "debug code in production" concern does not apply to a browser
test harness. The form, rule ID and expiry match the 108 existing DS162092
suppressions in this tree, including the sibling
`packages/hive-conductor/frontend/vite.config.ts:17,21`. No production file,
  scan scope, workflow or gate setting changed.

Executed evidence (working tree with the line present):

- `npx playwright test -c playwright.config.ts goal-inspector.spec.ts`
  (hive frontend): **4 passed**, exit 0 — the line is inert to the suite.
- `npx eslint e2e/goal-inspector.spec.ts e2e/fixtures/goal-inspector.tsx`:
  exit 0; `npm run lint`: exit 0 ("Frontend ESLint clean; 93 baselined warning
  groups remain", keyboard control check passed);
  `python3 scripts/check-frontend-accessibility.py`: exit 0.
- `green` admission class, with the controller's own invocation
  (`scripts/check-enqueue-merge-queue.py` loads the policy and calls
  `assess(..., force_autonomous=True)`), reproduced through
  `scripts/check-autonomous-merge.py --base 501a428e33… --head 92ce5cd0a1…
  --head-ref refs/heads/auto-2555 --check all`: **risk=green, eligible=true**,
  exit 0 — for the committed head and for the working tree with this line
  (a DevSkim ignore is not one of the policy's `SUPPRESSION_PATTERNS`; no
  RED, YELLOW or INTEGRITY reason).
- Suite inventory: comment-only change, no pytest identity added or removed;
  the zero delta in the front matter still holds.

Residual, stated plainly:

- DevSkim has no local CLI here (no dotnet), so the suppression's effect on
  alert 4557 is not locally reproducible; the next hosted scan confirms it.
  It cannot regress a gate: the `devskim` check-run already concluded
  `success` with the alert open.
- Queue admission at this head is held by the claim-stake only (the PR title
  opens with `WIP:` and the body carries the claim-stake marker; see
  `scripts/merge_queue_certification.py:claim_stake_reasons`). That is PR
  metadata outside this worktree and outside this role's permitted actions.

## Handoff / unresolved

- Full extraction of the remaining subsystem functions, registered actions,
  contextual persistent hosts, Agent/library discovery, authorized Project
  links and per-module retirement/browser security evidence remain unverified.
  Four fixture-driven browser tests are not server authorization or complete
  contextual parity evidence.
