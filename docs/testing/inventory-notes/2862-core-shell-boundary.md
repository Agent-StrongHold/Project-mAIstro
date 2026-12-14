---
inventory-delta:
  packages/hive-conductor/backend/tests: +5
---

# #2862 — hive-conductor split: core.host / core.shell boundary and package contributions

This slice implements the shell boundary of the Workshop split (issue #2862,
epic #2860). It is a partial implementation of the issue's AC list: the
enforced shell/package boundary, the mounted-package report reaching the
shell, the branding retirement, and the ledger reconciliation land here; the
worksurface-level shell scope (pattern picker, import/export, widget registry
as product surfaces) remains with the epic's sibling issues (#2861, #2863,
#2864).

## What landed

- **Package contributions:** `DesignStudio.tsx`, `DeckBuilder.tsx`,
  `FixedPageEditor.tsx`, `FixedPageArtifactEditor.tsx` and the canvas lib
  modules (`deckSanitizer`, `visualArtifactRenderer`, `designLoop`,
  `designLoopHost`, `deckTemplates`) moved from shell-owned `src/pages/` /
  `src/lib/` to `frontend/src/packages/canvas/` (git mv; history preserved).
- **Shell contract:** `src/packages/manifest.json` + `src/packageRegistry.ts`
  (typed contract, literal lazy loaders, own chunks); App.tsx renders package
  routes only through the registry; AppShell nav entries come from the
  manifest. DesignStudio/DeckBuilder ship as separate lazy chunks (~78 kB +
  ~31 kB), not eager shell imports. This does **not** prove the issue's
  minimal-shell criterion: App.tsx still compiles other subsystem pages and
  AppShell.tsx still places them in primary navigation. Accepted
  ADR-120326-b51e decision 1 requires contextual Project surfaces; decision 7
  requires replacement proof before deleting their legacy routes.
- **Boundary is a build error (DoD):** `scripts/check-shell-boundary.mjs`
  wired into `npm run build` and `npm run lint`, plus a `no-restricted-imports`
  ESLint rule (src/** except packageRegistry.ts and packages/**).
  `tests/ci/shell-boundary.test.cjs` (node --test, wired into ci.yml next to
  integration-scope.test.cjs) pins the decision procedure on fixture trees —
  node:test suites are not part of the pytest inventory.
- **Mounted-package report reaches the shell:** `lib/packageMounts.ts`
  projects `/health` `optional_routers` (the host's single mount authority,
  already pinned by test_degraded_mode_surface.py); `PackageMountGate`
  renders the honest "requires package X" state with the host's kind-only
  reason when a contribution's `requires_routers` are not all mounted.
- **Branding (AC-4):** mAIstro's Workshop / Workshop Agent copy across shell,
  login, setup, onboarding, docs, FastAPI title, and the served
  `conductor_name` default (`maistro/config/first_run.py`);
  `DEFAULT_CONDUCTOR_NAME` keeps the Python/API identifier. Frontend and
  backend e2e/spec assertions updated to the new copy.
- **Retirement ledger (AC-5):** the two `KEEP` rows for DesignStudio.tsx /
  DeckBuilder.tsx repointed to their package paths (no disposition change, no
  grant); WORKSPACE-RETIREMENT-DELETE-MAP.md records the reconciliation and
  the no-duplicated-authority statement. Playwright image allowlist
  (`tests/Dockerfile.playwright`) and the reviewed raw-HTML-sink path
  (`scripts/check-frontend-accessibility.py`) follow the move.

## Test delta

- `packages/hive-conductor/backend/tests/test_shell_package_contract.py`
  (+5): the shell↔host contract — manifest shape, every `requires_routers`
  entry names a router `backend/main.py` actually mounts, loader targets
  exist, registry LOADERS cover every manifest route. Real consumer tests of
  the manifest the shell reads; they fail when the host drops a router the
  shell expects.
- Path-only updates (no delta): two backend contract suites that read the
  moved frontend files by path (`test_design_loop_host_contract.py`,
  `test_design_studio_time_travel_contract.py`).
- Non-pytest: `tests/ci/shell-boundary.test.cjs` (5 node:test cases) — runs
  under `node --test` in the CI check job, not under the pytest inventory.
- `frontend/e2e/package-mount-report.spec.ts` (3 Playwright cases) — the
  frontend/e2e tree is not a pytest-inventory suite (the inventory counts
  `packages/hive-conductor/tests/e2e`, not `frontend/e2e`), so no delta row.
  Executed locally against a spec-owned Vite server (goal-inspector pattern):
  **3 passed** — unmounted router renders "Requires package Canvas & Design
  Studio" with the host's kind-only reason and zero design-API calls; /decks
  gates the same way; fully mounted renders the contributed page. This caught
  and fixed a real bug: a component child of `<Routes>` (react-router
  rejects it — route elements are now produced inline in App.tsx).

## Executed evidence

- `uv run pytest packages/hive-conductor/backend/tests -q` — 5430 passed,
  124 skipped, 0 failed (full package suite, re-run at the final head).
- `uv run pytest tests/test_check_frontend_accessibility.py` — 13 passed;
  `tests/test_playwright_harness_import_closure.py` — 2 passed.
- `node --test tests/ci/shell-boundary.test.cjs` — 5 passed.
- `npm run build` in packages/hive-conductor/frontend (tsc ×2 + boundary gate
  + vite build) — green; `npm run lint` — clean at the same 93 baseline
  groups (baseline keys renamed for moved files, counts unchanged).
- `uv run python scripts/check-workspace-retirement.py` — OK: 89 entries.
- `uv run python scripts/check-frontend-accessibility.py` — passed.
- `packages/hive-conductor/frontend/e2e/package-mount-report.spec.ts` —
  3 passed (see Test delta).
- Residual (not locally provable, unchanged in kind from prior attempts):
  the worksurface-level shell scope that remains with the epic's sibling
  issues.

## Verification round 2 (2026-12-13, this head) — CI gates re-run from scratch

Two CI gates actually failed at the round-1 head and were repaired with
real evidence (not scanner guesses):

- **frontend-typed-client ratchet** (exit 1): the move left 22 stale rows at
  the old `src/pages/` identities, and the branch introduced 3 new
  identities (`AppShell.tsx NavItem`, `RequiresPackage.tsx
  PackageMountGateProps` — new hand_typed debt; `packages/canvas/
  DeckBuilder.tsx:68` raw_fetch — the deck-assist fetch moved with the
  file). Repair, per the gate's own contract ("a fixed entry must be deleted
  in the change that removes the debt", no authorization needed for a
  shrink): the two new local types moved to `lib/` following the documented
  chatUi.ts convention ("Under `lib/` for the typed-client ratchet") —
  `NavItem` → new `lib/shellNav.ts`, `PackageMountGateProps` →
  `lib/packageMounts.ts` (its own projection contract) — and the moved
  deck-assist fetch now goes through the shared `apiPost` helper (same-origin
  is fetch's default; adds #1420 RUM instrumentation and ApiError detail,
  handled by the existing catch). Ledger banked with the gate's own
  `--write-baseline`: **67→46 hand-typed, 14→13 raw_fetch, zero additions**.
  No grant was added or needed; nothing was weakened.
- **doc links** (exit 1): M3-E-EXTRACTION-INVENTORY.md:43 still pointed at
  the moved DeckBuilder.tsx / deckSanitizer.ts paths — repointed.

Runtime proof the prior attempts could not produce locally: the
**docker-compose e2e UI harness ran here (CI-exact compose invocation)** —
first run 253 passed / 5 failed / 1 flaky, root-caused and repaired, second
run **266 passed, 0 failed, exit 0**:

- `tests/e2e/visual-artifact-boundary.spec.ts` still read the moved sources
  at their old paths at runtime (the only spec the branch's path sweep
  missed) — path constants updated to `packages/canvas/...`.
- `tests/e2e/app-shell-loading.spec.ts` used CSS selectors with an unescaped
  apostrophe (`[aria-label='Loading mAIstro's Workshop']`) — a parse error,
  not a product bug — re-quoted with double-quoted attribute values.
- The apiPost change exposed a real latent bug: `lib/debug.ts` read
  `import.meta.env.DEV` at module scope, which throws under the plain-esbuild
  deck harness (rum.ts already documents and guards this exact hazard); made
  defensive with rum.ts's documented pattern (semantics preserved in Vite:
  DEV && VITE_DEBUG_API !== "false"), verified by the green docker re-run.

Gates re-run green after the repairs: ruff check/format, mypy (10-package
argv), typed-client, doc-links, workspace-retirement, suite inventory,
a11y + bee-theme + no-shell-boundary drift, `npm run build`/`lint`,
node --test boundary 5/5, package-mount e2e 3/3, shell-contract backend
suites. The `conductor_name` Python identifier/setting key stays (API
contract); worksurface-level shell scope stays with epic siblings.
