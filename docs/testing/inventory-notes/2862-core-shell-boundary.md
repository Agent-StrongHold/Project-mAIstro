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

## Verification round 3 (2026-12-14, head 2aeb2c3429) — fresh evidence, no tree edits

The assigned verify job supplied no driver check-*.log files, so every
claim below was re-executed at this head; no tests were added or changed
(inventory-delta unchanged at +5; full `scripts/check-suite-inventory.py`
re-run: 21/21 suites match, 41530 identities, 0 duplicates).

- Boundary/DoD re-proven: `node --test tests/ci/shell-boundary.test.cjs`
  5/5; an independent out-of-tree fixture (a shell file importing
  `../packages/canvas/...` into `src/`) makes the gate exit 1 naming the
  file, and the same tree without the import exits 0. `npm run build` and
  `npm run lint` green (boundary gate runs in both; package.json:8,10).
- AC2 chunk separation re-proven by a fresh build: DesignStudio 78.69 kB
  and DeckBuilder 31.48 kB ship as package chunks; App.tsx imports the
  canvas pages only via `src/packageRegistry.ts`.
- AC3 re-proven: `test_shell_package_contract.py` +
  `test_degraded_mode_surface.py` 14 passed;
  `e2e/package-mount-report.spec.ts` 3 passed against a real Vite server;
  backend authority confirmed at `backend/main.py:108-157`
  (`app.state.optional_routers`), projected (not duplicated) by
  `lib/packageMounts.ts`.
- AC4/AC5 gates re-run green: `check-frontend-no-bee-theme.py`,
  `check-workspace-retirement.py` (89 entries, 78 tolerated importers,
  canvas KEEP rows at their package paths), `check-design-model-egress.py`,
  `check-secret-field-labels.py`, `check-merge-markers.py`; hive backend
  contract suites 23 passed; ruff check/format clean; mypy 10-package argv
  clean (1046 files); `tests/test_check_frontend_accessibility.py` +
  `tests/test_playwright_harness_import_closure.py` 15 passed.
- AC1 remains UNMET at this head, unchanged in kind: `App.tsx:29-53` still
  lazy-imports ~22 subsystem pages and the fresh build still ships their
  chunks (Goals 10.38 kB, Backlog 22.75 kB, DagRuns, DagBuilder,
  Capabilities, Missions, Quotas, AuditLog, Containers, Schedules, RSI,
  Memory, WorkItems, KnowledgeBase, Chat, Approvals, Attention, CLI);
  `AppShell.tsx:41-110` still registers them as permanent primary-nav
  entries (ADR-120326-b51e decision 1 disallows permanent subsystem
  destinations). Pattern picker / import / export / widget registry product
  surfaces do not exist in the shell; #2861 owns their protocol layer and
  does not depend on #2862, so this shell-scope criterion stays #2862's own
  acceptance. Repair direction (per decision 7): migrate each subsystem
  surface to a contextual Project host and prove the replacement BEFORE
  removing its route/nav row — not a route purge.

## Repair round 4 (2026-12-14, this branch) — contextual Project composition + Project-first nav

Implementation round for the AC1 gap every prior verification recorded. Two
lands, ordered per ADR-120326-b51e decision 7 (inventory-first, deletion-last;
never a route purge):

1. **Contextual Project hosts landed** (the replacement behavior decision 1
   requires): `frontend/src/components/ProjectComposition.tsx` renders the ONE
   shared composition runtime at Project scope inside the canonical Project
   host (`pages/ProjectHost.tsx`), keyed to the resolved (workspace, project,
   epoch). It speaks the existing backend authority — `routes/project_widgets.py`
   GET/full-save/pin/adaptive and `routes/composition.py`'s Project granular
   controls (add/configure/move/resize/remove/widget-data) — no new store, no
   second authority. Subsystem capabilities (goals, runs, backlog, attention,
   chat sessions, design, notes) are now reachable as composition widgets
   inside any Project.
2. **Project-first navigation (decision 1 compliance):** AppShell `fullNav`
   shrinks to Home + Credentials + Settings (the "nearly every user needs
   this" set plus the account utilities the migration inventory explicitly
   carves out). All subsystem destinations (Chat, Goals, Attention, Approvals,
   Design Studio, DAG Builder/Runs, Schedules, Missions, Backlog, Capabilities,
   Quotas, Inner Temple, RSI, Containers, CLI, Audit) hold NO permanent nav
   row; their deep-link routes stay registered (no route purge — #2274 owns
   the burn) and the canvas manifest contributes no nav entry. The
   capabilities-driven nav filter is gone — no permanent row carries a gate;
   #373's contract lives at PermissionBoundary + the API. The machine-checked
   inventory pair is reworked in step: `tests/e2e/navigation-coverage.spec.ts`
   (permanent rows: Home/Credentials/Settings; URL-only walks for every
   retired row, scoped ones under admin; "no rail entry claims a URL-only
   destination" is now asserted) and `packages/hive-conductor/docs/route-inventory.md`.

Spec updates (rail-transport → deep-link/same-document navigation, semantics
preserved): `authorization.spec.ts` (RSI grant state now read at the
PermissionBoundary, not the rail), `design-studio-truthfulness.spec.ts`,
`goal-run-roundtrip.spec.ts`, `workspace-approvals-shell.spec.ts`,
`workspace-attention-shell.spec.ts`, `workspace-capabilities-shell.spec.ts`,
`app-shell-loading.spec.ts` (rail signal → Settings), `rsi-polling-resilience.spec.ts`
and `dag-builder-unmount-cleanup.spec.ts`/`dag-builder-keyboard-save-race.spec.ts`
(unmount-under-test steps stay SPA via same-document pushState+popstate;
arrivals are fresh loads — the first post-login popstate arrival raced the
login flow twice and was replaced with `goto`).

New tests: `tests/e2e/project-composition.spec.ts` (3 intercepted Playwright
cases: shared renderer at Project scope with honest ok/denied/unknown-module
states and Project-scope widget-data reads; the durable controls hit the
PROJECT composition endpoints revision-checked, never Home's; a refused write
names the conflict and re-syncs). Executed against the CI-exact docker
harness: **269 passed, 0 failed, 0 flaky** (includes every touched spec).

inventory-delta: unchanged at backend +5 — the new tests live in the Playwright
UI suite (`packages/hive-conductor/tests/e2e`), which the suite inventory does
not count as a pytest suite (`scripts/check-suite-inventory.py` re-run:
21/21 suites match, 41530 identities, 0 duplicates — identical to round 3).

## Executed evidence (this round)

- `npm run build` (frontend): boundary gate + tsc ×2 + vite — green; package
  chunks unchanged (DesignStudio 78.69 kB, DeckBuilder 31.48 kB); ProjectHost
  chunk grows to 11.62 kB with the composition host.
- `npm run lint` + `check:keyboard`: green (93 baseline warning groups unchanged).
- `node --test tests/ci/shell-boundary.test.cjs`: 5/5 (boundary decision
  procedure unchanged; no shell file imports package UI).
- Docker UI harness (CI-exact: `docker compose -f docker-compose.test.yml -f
  docker-compose.e2e-port.yml --profile test up --build --abort-on-container-exit
  --exit-code-from e2e-tests e2e-tests`): **269 passed, 0 failed, exit 0** —
  navigation-coverage, authorization, project-composition, composition-runtime,
  and every touched spec included.
- Backend: `pytest test_shell_package_contract.py test_degraded_mode_surface.py
  test_project_composition_routes.py test_project_composition.py
  test_composition_runtime.py -q` — 104 passed.
- Gates: ruff check/format clean; `check-frontend-typed-client.py` (13 raw fetch
  / 46 hand-typed tolerated, none new); `check-frontend-no-bee-theme.py`,
  `check-workspace-retirement.py` (89 entries unchanged), `check-frontend-accessibility.py`,
  `check-design-model-egress.py`, `check-secret-field-labels.py`,
  `check-merge-markers.py`, `check-doc-links.py` (0 broken), `check-suite-inventory.py`
  (21/21) — all green.

## Remaining AC1 gap (honest disposition)

The deep-link routes still compile to lazy chunks (Goals 10.38 kB, Backlog
22.75 kB, ...), so the "no page compiled in that fails the test" end-state is
not yet reached — decision 7 forbids deleting those routes before their #2274
retirement rows burn (replacement behavior landed this round; browser evidence
included). Route/row retirement is #2274's authority and outside this lane's
ledger permissions. AC1 is PARTIAL→substantially advanced: nav is Project-first
(machine-checked), contextual Project composition is live and proven; the
remaining step is the #2274 burn per migration-inventory rule 2.

## Verification round 5 (2026-12-15, merged head 45538b3506) — develop sync resolved, fresh evidence

The assigned repair round's first task was the blocked develop sync: the prior
attempt died at the provider layer mid-merge (MERGE_HEAD 5fe850ae09 staged, one
`ATTEMPT-RETRO.md` conflict). Salvaged in place (both retro sides preserved;
merge committed as 13808aca7c), then `git merge origin/develop` (0d811a2355,
#2897) completed the sync to the lane base (45538b3506). The merges changed
nothing under `packages/hive-conductor/` and nothing in `quality/`; the
branch-vs-develop quality deltas are this branch's own documented
pages→packages ledger reconciliations (f55f1f90e7).

Re-executed at the merged head (no driver check-*.log files supplied; no code
changed — inventory-delta unchanged at backend +5):

- Boundary/DoD non-vacuously re-proven: `node --test
  tests/ci/shell-boundary.test.cjs` 5/5; out-of-tree violating fixture (shell
  file importing `../packages/canvas/widget`) makes the gate exit 1 naming the
  file, clean fixture exits 0; `npm run build` (boundary gate + tsc ×2 + vite)
  and `npm run lint` + `check:keyboard` green; DesignStudio 78.69 kB /
  DeckBuilder 31.48 kB still ship as separate package chunks.
- AC3: shell/degraded/composition backend suites 104 passed (same set and count
  as round 4); `e2e/package-mount-report.spec.ts` 3/3 against the spec-owned
  Vite server; authority chain `backend/main.py:115,157` →
  `lib/packageMounts.ts:64-67` intact.
- AC4/AC5: `check-frontend-no-bee-theme.py` OK; `check-workspace-retirement.py`
  89 entries match.
- Shared CI gates with the merged develop content: ruff check/format clean
  (8024 files), mypy (AGENTS.md argv) clean (1046 files), suite-inventory 21/21,
  typed-client none new, merge-markers/doc-links/backlog-consistency OK,
  CI-exact vulture (`check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`) exit 0 with 1195 identities
  matched against base 0d811a2355eb.
- Merged-in suites pass here: `test_unattended_effect_approval_refusal.py`
  4 passed; golden-baseline/parity v2 suites 54 passed.
- AC1 remains PARTIAL, unchanged in kind: subsystem routes still compile to
  lazy chunks; nav is Project-first; the route/row burn stays #2274's authority
  (decision 7), sibling shell scope stays with #2861/#2863/#2864.

## Verification round 6 (2026-12-15, head f63d3f860e) — full independent re-verification, no tree changes

Verify/writer round; no product or test code added or changed
(inventory-delta unchanged at backend +5). Every claim below re-executed at
this head (no driver check-*.log files supplied):

- Boundary/DoD non-vacuously re-proven: `node --test
  tests/ci/shell-boundary.test.cjs` 5/5; independent out-of-tree fixture
  (shell file importing `../packages/canvas/widget`) → gate **exit 1** naming
  `src/lib/Bad.tsx`, clean fixture → **exit 0**; `npm run build` (boundary
  gate first: package.json:8) + `npm run lint` (package.json:10) +
  `check:keyboard` green; ESLint `no-restricted-imports` at
  eslint.config.js:86; DesignStudio 78.69 kB / DeckBuilder 31.48 kB ship as
  package chunks.
- AC3 re-proven: backend shell/degraded/composition suites **104 passed**;
  `e2e/package-mount-report.spec.ts` **3/3**; authority chain
  `backend/main.py:115,157` → `lib/packageMounts.ts:64-67` projection
  inspected.
- AC4/AC5 re-proven: `check-frontend-no-bee-theme.py` OK; copy spot-checked
  (AppShell.tsx:141, WorkspaceAgentDock.tsx:46, first_run.py:42);
  `check-workspace-retirement.py` 89 entries match; ProjectComposition
  reuses `services.home_layouts` — no second store/authority.
- Shared CI gates: ruff check/format clean (8024 files), mypy (AGENTS.md
  argv) clean (1046 files), suite-inventory 21/21, typed-client none new,
  CI-exact vulture exit 0 (1195 identities, base 0d811a2355eb), radon
  124→124, reachability/dispositions OK, promotion-surface,
  shipped-surface-truth (--require-clean), retired-guidance,
  frontend-api-routes, merge-markers, doc-links, backlog-consistency,
  frontend-accessibility, secret-field-labels, design-model-egress all
  green; `check-m3e-conformance-exit.py` exit 0.
- Merged-in content: parity/golden v2 54 passed;
  `test_unattended_effect_approval_refusal.py` 4 passed; `test_first_run.py`
  + `test_no_ungoverned_model_path.py` 16 passed.
- Docker-harness differential: `git diff 7609e44d2d HEAD --
  packages/hive-conductor` empty (byte-identical to the head where the
  CI-exact harness ran 269 passed / 0 failed), and the sync's
  `governed_invocation.py` is not in hive's import closure.
- AC1 remains PARTIAL, unchanged: fresh build still ships subsystem chunks
  (Goals 10.38 kB, Backlog 22.75 kB, …); dependency #2274 confirmed **open**;
  the burn and the remaining shell scope (pattern picker, import/export,
  widget registry) stay with #2274/#2861/#2863/#2864 per the issue's own
  dependency line. No in-lane repair exists that does not duplicate another
  issue's authority (shrink-only ledger + ADR decision 7).

## Verification round 7 (2026-12-15, merged head e718da2583) — develop sync to 09ad85d61e resolved, fresh evidence

Resolved the interrupted develop sync (one ATTEMPT-RETRO.md conflict, house
pattern: this lane primary, #2889 retro as appendix; merge committed as
e718da2583). The merge changed nothing under `packages/` and nothing in
`quality/`; no tests added or changed — inventory-delta unchanged at backend
+5 (`scripts/check-suite-inventory.py` re-run: 21/21 suites match).

Re-executed at the merged head: `node --test
tests/ci/shell-boundary.test.cjs` 5/5; fresh `npm run build` green
(DesignStudio 78.69 kB / DeckBuilder 31.48 kB package chunks); backend
shell/degraded/composition suites 104 passed; `e2e/package-mount-report.spec.ts`
3/3; `check-frontend-no-bee-theme.py` and `check-workspace-retirement.py`
(89 entries) OK; ruff check/format clean; CI-exact vulture exit 0 (1195
identities, base 09ad85d61ee5, no amendment); merge-markers + doc-links
green. AC1 remains PARTIAL (subsystem chunks still ship; burn is #2274's,
shell scope with #2861/#2863/#2864); `packages/hive-conductor` byte-identical
to f63d3f860e so the round-4 docker harness evidence (269 passed / 0 failed)
carries over.

## Verification round 8 (2026-12-15, head aa1942ed40) — verify phase, driver checks supplied + independent re-execution

Verify/writer round at the exact assigned head aa1942ed40 (only delta over 02bd617e4d:
round-8 repair docs). Driver check-*.log files supplied this time and all green:
`uv sync --locked --extra dev` OK; `ruff check .` all checks passed; `ruff format
--check .` 8026 files; pytest `test_first_run.py` + `test_no_ungoverned_model_path.py`
16 passed; pytest hive contract suites (design-loop host, time-travel, setup-first-run,
shell/degraded) 28 passed; suite-inventory hive-backend 5555 / maistro-core 21095 /
maistro-design 783. Every claim below re-executed by the verifier at this head
(inventory-delta unchanged at backend +5; full `check-suite-inventory.py`: 21/21
suites, 41554 identities, 0 duplicates):

- Boundary/DoD non-vacuously re-proven: `node --test tests/ci/shell-boundary.test.cjs`
  5/5; independent out-of-tree fixture (`src/lib/Bad.tsx` re-exporting
  `../packages/canvas/widget`) → gate exit 1 naming the file, clean fixture → exit 0;
  fresh `npm run build` green (boundary gate first: package.json:8), DesignStudio
  78.69 kB / DeckBuilder 31.48 kB as package chunks; ESLint `no-restricted-imports`
  confirmed at eslint.config.js:84-95.
- AC3 re-proven: shell/degraded/composition suites **104 passed**; backend authority
  `backend/main.py:100-157` (`app.state.optional_routers`, kind-only public error);
  `lib/packageMounts.ts` projects `/health` (no second authority); App.tsx:248-259
  renders package routes only through the registry loop, each wrapped in
  PackageMountGate; `e2e/package-mount-report.spec.ts` **3/3**.
- AC4/AC5 re-proven: `check-frontend-no-bee-theme.py` OK (AppShell.tsx:141 "mAIstro's
  Workshop", WorkspaceAgentDock.tsx:46 "Workshop Agent");
  `check-workspace-retirement.py` 89 entries match; `check-merge-markers.py` OK;
  CI-exact vulture exit 0 (1195 identities, base 09ad85d61ee5, unclassified 0).
- Closure keywords: 0 in PR #2881 body ("Refs #2862" only) and 0 in commit subjects
  09ad85d61ee5..HEAD (snapshot + git log scan).
- Hosted CI at aa1942ed40: 81 check-runs — 39 success, 42 in_progress at snapshot →
  integration UNVERIFIED.
- AC1 end-state remains UNMET at this head, re-proven by the fresh build: subsystem
  chunks still ship (Goals 10.38 kB, Backlog 22.75 kB, DagRuns 9.82, DagBuilder 20.89,
  Missions 18.54, RSI 18.05, Chat 16.64, Attention 16.33, KnowledgeBase 17.03, …) and
  App.tsx:30-53 still lazy-imports ~22 subsystem pages. Nav is Project-first
  (AppShell fullNav = Home/Credentials/Settings only). Deep-link routes are retained
  pending the open #2274 burn (ADR-120326-b51e decision 7, deletion-last); the
  worksurface shell scope (pattern picker, import/export, widget registry) stays with
  open siblings #2861/#2863/#2864 per the issue's dependency line. No in-lane repair
  exists that does not duplicate another issue's authority.

## Repair round 9 (2026-12-15, head d4b76b287a32) — full re-validation, dependency gate characterized

No tests added, removed or changed this round (no inventory delta). Full fresh
evidence in `2862-REPAIR-ROUND9.md`; summary of executed results:

- All in-lane gates re-run green at d4b76b287a32: ruff check/format (8026 files),
  CI-exact vulture 1195→1195 (unclassified 0, never_allowlist 0),
  `test_shell_package_contract` + `test_degraded_mode_surface` 14 passed,
  `node --test tests/ci/shell-boundary.test.cjs` 5/5, retirement 89 entries / 78
  tolerated importers, branding + merge-marker gates OK, `npm run build` green.
- DoD negative probe re-executed fresh: a new shell file re-exporting canvas
  DesignStudio failed `npm run build` with `core.shell boundary violation (issue
  #2862)` before compilation; probe removed in the same command, tree clean.
- `e2e/package-mount-report.spec.ts` 3/3 fresh (honest requires-package state when
  a required router is unmounted; mounted → contributed page).
- AC1 end-state reconfirmed unmet by the fresh build (same subsystem chunk set as
  round 8). The candidate in-lane repairs were each evaluated and rejected with
  recorded reasons (route deletion = open #2274 authority under decision 7;
  package-manifest re-pointing = duplicates open #2552 module-registry authority;
  further stateless extraction = explicitly not acceptance; alias-gate hardening =
  unreachable hole — no tsconfig paths/Vite aliases exist; ledger amendment =
  vulture passes exactly). Fragment→owner map recorded in 2862-REPAIR-ROUND9.md:
  worksurface scope → #2861/#2863/#2864, worksurface tabs → #2553, module registry
  → #2552, persistent composition runtime → #2554, route burn → #2274 (all open at
  snapshot 2026-12-15T00:52Z; issue body declares "Depends on #2861, #2551, #2274").
- Verdict BLOCKED (dependency-gated, handoff-ready): not a develop-sync conflict —
  origin/develop (09ad85d61ee) is the merge-base ancestor of HEAD. The lane resumes
  when #2274 lands route burn and/or #2861/#2863/#2864 land the worksurface scope.

## Repair round 10 (2026-12-15) — develop sync to 330ca84812 (#2898) + full re-validation at merged head aa4f86c816

The incoming block was a develop sync: origin/develop advanced 09ad85d61ee →
330ca84812 (#2898 stale-baseline gate, 15 files). The merge auto-resolved
everything except this retrospective file (resolved this-lane-primary with the
L2884 retro preserved as an appendix, house pattern); `git diff
066984a984..HEAD -- quality/` shows exactly develop's three #2898 rows — zero
ledger drift from the merge. All results below were executed fresh at the
merged head aa4f86c816; no product code changed this round (docs + sync only):

- ruff check (all passed) + ruff format --check (8034 files); CI-exact vulture
  `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1195→1195,
  exit 0 — no unbanked identities, so the CI-repair ledger amendment is
  not applicable this round.
- New #2898 gates green at the merged head:
  `check-stale-baselines.py --inventory quality/stale-baseline-inventory.json`
  (`ok: 3 artifact(s)`), `capture-baseline-provenance.py --mode verify`
  (`verified`), `check-reachability.py` (1628 modules / 75 unreachable).
- `test_shell_package_contract` + `test_degraded_mode_surface` 14 passed;
  develop-merged `tests/test_check_stale_baselines.py` +
  `tests/test_capture_baseline_provenance.py` plus design-loop / time-travel /
  setup-first-run contract suites: 79 passed.
- `node --test tests/ci/shell-boundary.test.cjs` 5/5 (static + dynamic negative
  fixtures, seam exemption, non-package relative specifier non-violation).
- `npm run build` green. DoD negative probe re-executed fresh at this head: a
  new shell file re-exporting `./packages/canvas/DesignStudio` made the
  boundary step exit 1 (`core.shell boundary violation (issue #2862)`) and the
  build fail; probe removed in the same command, tree clean.
- `e2e/package-mount-report.spec.ts` 3/3 fresh; AC3 chain re-read in source:
  `backend/main.py:115,157` records `app.state.optional_routers`, served on
  `/health`; `src/lib/packageMounts.ts` projects it into
  `PackageMountGateProps`; `components/RequiresPackage.tsx` renders the honest
  requires-package state.
- Retirement 89 entries / 78→78 tolerated importers, branding + merge-marker +
  shipped-surface-truth + suite-inventory (21 suites) + typed-client (none new)
  all green.
- AC1 end-state reconfirmed unmet by evidence at the merged head:
  `src/App.tsx:27-47` still lazy-imports ~21 subsystem pages and the same
  subsystem chunk set (Goals 10.38 kB, Backlog 22.75 kB, DagRuns 9.82 kB,
  DagBuilder 20.89 kB + ~15 more) is emitted. All eight gate dependencies are
  OPEN at the dispatch snapshot (2026-12-15T01:52Z): #2274, #2551, #2861,
  #2552, #2553, #2554, #2863, #2864. No in-lane AC1 repair exists that does not
  duplicate an open issue's authority; resolution is the owner decision
  recorded in the retros (land the dependencies, then burn routes per
  ADR-120326-b51e decision 7, or re-scope the issue).
