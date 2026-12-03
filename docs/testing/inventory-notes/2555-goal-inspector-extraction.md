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

## Handoff / unresolved

- `npm --prefix packages/hive-conductor/frontend run lint` **fails** because
  `accessibility-baseline.json` still allows one each of
  `src/pages/Goals.tsx:jsx-a11y/click-events-have-key-events` and
  `src/pages/Goals.tsx:jsx-a11y/no-noninteractive-element-interactions`.
  The extracted rows now use a semantic Run button, removing both findings.
  Reducing those stale allowances requires a permitted baseline-edit lane;
  this worker's no-ledger-edit rule forbids changing them. No warnings were
  suppressed, moved into a new baseline, or reintroduced to satisfy the gate.
- That intentional keyboard repair changes whole-row mouse activation to an
  explicit Run button. The adjacent existing
  `tests/e2e/goal-run-roundtrip.spec.ts:281` still clicks the row itself; its
  selector needs updating to the Run button (or row activation must be retained
  accessibly). That spec was inspected but **not executed** against a live app.
- Full extraction of the remaining subsystem functions, registered actions,
  contextual persistent hosts, Agent/library discovery, authorized Project
  links and per-module retirement/browser security evidence remain unverified.
  Four fixture-driven browser tests are not server authorization or complete
  contextual parity evidence.
