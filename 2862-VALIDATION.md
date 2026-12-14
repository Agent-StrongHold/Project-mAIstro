# #2862 bounded salvage and validation

## Frozen scope
- Issue #2862 only; starting HEAD f55f1f90e7. No GitHub operations.
- Preserve already-staged develop merge fb5ff64db2 (confirmed ancestor of origin/develop). Resolve only ATTEMPT-RETRO.md; incoming #2827 code/notes/ledger are merge content, not new lane edits.
- Inspect existing host/shell implementation, boundary gate, package mount tests, branding and retirement references; run focused frontend/backend validation and relevant CI gates.
- Backups: ../incoming-2862.patch, ../incoming-2862-index.patch, ../incoming-2862-retro-head.md, ../incoming-2862-retro-merge.md.
- No check-*.log files exist in the supplied job directory. Earlier verification claims are not current evidence.

## Diagnosis and assumptions
Prior attempts left a develop merge unresolved in the shared retrospective, then failed at the provider layer. The existing implementation is substantial; rebuilding it would discard salvage. The smallest durable change is to resolve the retrospective, preserve all staged merge content, and commit fresh acceptance evidence. Full predecessor retros remain in both merge parents and external backups.

## Results
- `node --test tests/ci/shell-boundary.test.cjs`: 5 passed, including static and dynamic forbidden-import negative fixtures.
- `uv run pytest packages/hive-conductor/backend/tests/test_shell_package_contract.py packages/hive-conductor/backend/tests/test_degraded_mode_surface.py -x -q`: 14 passed (4.37s).
- `uv run ruff check .`: passed. `uv run ruff format --check .`: 8010 files already formatted.
- `check-workspace-retirement.py`: 89 entries match; 78 tolerated importers unchanged.
- `check-frontend-no-bee-theme.py`, `check-design-model-egress.py` (38 modules/4 pages), `check-secret-field-labels.py`, `check-merge-markers.py`: passed via `uv run python scripts/<name>`.
- Initial `npm run build` at repository root failed with `ENOENT: no such file or directory .../package.json`; rerun from the actual frontend directory required.
- From `packages/hive-conductor/frontend`: `npm run build` passed (tsc + Vite; separate DesignStudio 78.69 kB and DeckBuilder 31.48 kB chunks), `npm run lint` passed (93 existing baselined warning groups), `npx playwright test e2e/package-mount-report.spec.ts --reporter=line` passed 3/3 (5.7s). Browser tests render the real App/router/gate against stubbed auth/health and assert no design requests while unmounted.
- Actual-build negative probe: created a new `src/BoundaryProbe2862.tsx` re-exporting canvas DesignStudio; `npm run build` failed before compilation with `core.shell boundary violation` naming that file. Removed only the probe in `finally`; existing source was not modified.
- `uv run python scripts/check-suite-inventory.py`: all 21 suites match; 41467 unique identities, zero copied-test duplicates. No baseline changes.
- Additional `uv run pytest` over `test_design_loop_host_contract.py`, `test_design_studio_time_travel_contract.py`, `test_setup_first_run_questions.py` in the hive backend: 23 passed (4.30s).
- No tests added this round. Corrected the existing #2862 inventory note's overclaim that lazy chunks prove minimal shell ownership; inventory-delta remains +5 from the original implementation.

## Acceptance gap found by inspection
`src/App.tsx:27-51` still imports subsystem pages; `AppRoutes` retains permanent Goals, Runs, Backlog, Capabilities, etc. ADR-120326-b51e decision 1 explicitly disallows permanent subsystem navigation, and decision 7 forbids deleting routes before replacement proof. Lazy chunks and a canvas-only extraction do not establish the issue's core.shell-only acceptance criterion. This is not safe to repair by deleting routes or introducing another registry/authority in this salvage round. `components/AppShell.tsx:42-110` confirms those are permanent primary-nav entries, not merely retained compatibility deep links. The executed Vite build produces Goals, Backlog, DagRuns, Capabilities, etc. chunks as well as canvas chunks.

## Acceptance disposition
1. **UNMET/PARTIAL:** existing host `_include_optional_router` owns mounting/reporting/degraded startup (14 passing contract tests), but core.shell still owns permanent subsystem routes/navigation. Pattern picker/import/export/widget-registry integrated behavior is UNVERIFIED. ADR migration-first rule takes precedence over an unsafe route purge.
2. **PROVEN for current import forms:** DesignStudio/DeckBuilder/canvas live under src/packages/canvas, routed through registry; fresh build/lint, 5 boundary fixture tests, and actual-build negative probe pass. Computed imports/aliases are not claimed covered by this regex gate.
3. **PROVEN:** 3 real-App browser tests show mounted page vs explicit Requires package Canvas & Design Studio; Python tests pin host module names and degraded report. Browser auth/health responses are intercepted; live Docker integration is UNVERIFIED this round.
4. **PARTIAL EVIDENCE:** fresh bee-theme gate passes; code inspection confirms Workshop title and Workshop Agent copy, plus setup tests pass. Exhaustive branding across every deployed surface is UNVERIFIED.
5. **PARTIAL EVIDENCE:** retirement check passes 89 entries; registry/mount gate reuse existing report and authorization. No new production authority introduced this round. Exhaustive route/store/auth equivalence is UNVERIFIED.
DoD build-error mechanism is proven; all-criteria completion is not. Verdict: NEEDS-REPAIR.

## Checkpoint and residual risks
Only #2862 was processed (checked 1, partial 1, completed 0, skipped 0). Resolve remaining shell scope using canonical Project/module composition, then run integrated acceptance. Incoming develop fusion changes were preserved unchanged, including its existing vulture row removal; this lane neither authored nor amended that ledger change. Broad fusion/runtime suites and hosted CI were not re-run. No GitHub mutations or destructive git operations used.

---

# Repair round 4 (2026-12-14) — contextual Project composition + Project-first nav (AC1 repair)

Head: this branch (7c722d8a1f + this round's commit). No check-*.log files were
supplied in this round's job directory either; all evidence below is executed
locally at the final head.

## What landed (decision-7 order: replacement first, no route purge)

- `frontend/src/components/ProjectComposition.tsx` (new): the shared
  composition runtime at Project scope inside `pages/ProjectHost.tsx`, wired to
  the existing backend authority (`routes/project_widgets.py` GET/pin/adaptive;
  `routes/composition.py` Project add/configure/move/resize/remove/widget-data).
  No new store; the same `services.home_layouts` authority Home uses, one
  revision contract, same shared renderer.
- `frontend/src/components/AppShell.tsx`: permanent nav shrunk to Home +
  Credentials + Settings (ADR-120326-b51e decision 1). All subsystem
  destinations keep their deep-link routes but hold no permanent nav row;
  capabilities-driven nav filter removed (no gated permanent rows remain).
- `frontend/src/packages/manifest.json`: canvas package contributes no nav
  entry (decision 1 names Design Studio); routes unchanged.
- Machine-checked inventory reworked in step: `tests/e2e/navigation-coverage.spec.ts`
  + `packages/hive-conductor/docs/route-inventory.md` (URL-only rows assert
  render + rail absence + no active rail entry).
- Spec transport updates (7 specs) preserving semantics: rail clicks → deep
  links; SPA-under-test steps → same-document pushState+popstate (the first
  post-login popstate arrival raced the login flow in two consecutive harness
  runs, so test arrivals are fresh loads — documented in-file).
- New: `tests/e2e/project-composition.spec.ts` (3 cases). Frontend e2e
  `app.spec.ts` nav assertion now pins the Project-first rail.

## Acceptance disposition after this round

1. **AC1 — PARTIAL, substantially advanced.** core.shell's permanent chrome is
   now the Project-first set (machine-checked); contextual Project hosts are
   live and proven; no route/store/authorization authority duplicated (the
   composition reuses `services.home_layouts` + the project authorization).
   Remaining: deep-link routes still compile to lazy chunks; their deletion
   waits on the #2274 burn (migration-inventory rule 2 — deletion-last, browser
   evidence now exists). Pattern picker/import/export stay with #2861/#2863/#2864.
2. **AC2 — PROVEN** (unchanged): boundary build error re-verified (5/5 node
   tests + npm build/lint gates), package chunks unchanged.
3. **AC3 — PROVEN** (unchanged) + strengthened: project composition exercises
   the same package-mount honesty surface; 104 backend composition/contract
   tests pass.
4. **AC4 — PROVEN** for shipped copy: no-bee-theme gate green; new UI copy
   avoids retired words.
5. **AC5 — PROVEN**: retirement ledger untouched and matching (89 entries);
   no duplicated authority introduced.

## Executed evidence

- `npm run build` / `npm run lint` / `check:keyboard` (frontend): green.
- `node --test tests/ci/shell-boundary.test.cjs`: 5 passed.
- Docker UI harness, CI-exact invocation (+ documented e2e-port override for
  this machine's bound 8101): **269 passed, 0 failed, 0 flaky, exit 0** at the
  final head (5.7m). Includes navigation-coverage, authorization,
  project-composition (new), composition-runtime, and every touched spec.
- `uv run pytest packages/hive-conductor/backend/tests/{test_shell_package_contract,test_degraded_mode_surface,test_project_composition_routes,test_project_composition,test_composition_runtime}.py -q`: 104 passed.
- `uv run ruff check .` / `ruff format --check .`: clean (8013 files).
- Gates: typed-client (none new), bee-theme, workspace-retirement (89 match),
  a11y, design-model-egress (38 modules/4 pages), secret-field-labels,
  merge-markers, doc-links (0 broken), suite-inventory (21/21, 41530 identities).

---

# Verification round 5 (2026-12-15) — develop sync to 0d811a2355 + fresh evidence at merged head 45538b3506

No check-*.log files were supplied in this round's job directory either; every
claim below was re-executed locally at the merged head. No product/test code
was added or changed (inventory-delta unchanged at backend +5).

## Develop sync resolved (the block this round was assigned to resolve)

- The prior attempt died at the provider layer mid-merge, leaving MERGE_HEAD
  5fe850ae09 staged with one conflict (`ATTEMPT-RETRO.md`, per-lane scratch).
  Salvaged in place — both retro sides backed up to `../salvage-2862/`, conflict
  resolved preserving both retros (this lane primary, #2888 round as a
  develop-lineage appendix), merge committed as 13808aca7c. No reset/clean/restore.
- Completed the sync to the lane's develop base: `git merge origin/develop`
  (0d811a2355, #2897) — again only `ATTEMPT-RETRO.md` conflicted (L2886's retro
  landed on develop); resolved the same way, committed as 45538b3506.
- Ledger drift check (AGENTS.md rule): `git diff --numstat origin/develop --
  quality/` shows only this branch's own documented reconciliations
  (typed-client 2/24, shipped-surface 0/10 — the pages→packages row moves of
  f55f1f90e7, workspace-retirement 3/3 — the 89-entry split ledger). The merges
  themselves changed nothing in quality/ (`git diff 13808aca7c 45538b3506 --
  quality/` is empty): no rows lost by the sync.

## What the sync brought in (and what it touches)

`packages/maistro-core/.../capabilities/governed_invocation.py` +
`test_unattended_effect_approval_refusal.py` (#2897), the cross-product parity
oracle v2 + golden-baseline v2 fixtures (#2883), epic-2888 planning docs, and
ADR-121426-1c9d. Nothing under `packages/hive-conductor/` changed — the #2862
surface is untouched by the sync.

## Executed evidence (merged head 45538b3506)

- **DoD/AC2:** `node --test tests/ci/shell-boundary.test.cjs` 5/5; `npm run
  build` (boundary gate + tsc ×2 + vite) green; `npm run lint` + `check:keyboard`
  green. Non-vacuity probe (out-of-tree fixture): a shell file importing
  `../packages/canvas/widget` makes the gate **exit 1** naming `src/lib/Bad.tsx`;
  the same tree without the import **exits 0**. Build still ships DesignStudio
  78.69 kB / DeckBuilder 31.48 kB as separate package chunks.
- **AC3:** `pytest test_shell_package_contract.py test_degraded_mode_surface.py
  test_project_composition_routes.py test_project_composition.py
  test_composition_runtime.py -q` — 104 passed (identical to round 4);
  `npx playwright test e2e/package-mount-report.spec.ts` — 3/3; authority chain
  intact (`backend/main.py:115,157` records `app.state.optional_routers`;
  `lib/packageMounts.ts:64-67` projects `/health`, no duplication).
- **AC4/AC5:** `check-frontend-no-bee-theme.py` OK; `check-workspace-retirement.py`
  89 entries match.
- **Shared CI gates after the merge:** ruff check clean + 8024 files formatted;
  mypy (AGENTS.md 7-package argv) clean in 1046 files; suite-inventory 21/21;
  typed-client none new; merge-markers OK; doc-links all resolve;
  `check-backlog-consistency.py` OK (167 items); **CI-exact vulture**
  (`check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'`) exit 0 — 1195 reviewed identities matched, base
  0d811a2355eb (no ledger amendment needed).
- **Merged-in suites pass at this head:**
  `test_unattended_effect_approval_refusal.py` 4 passed; `tests/`
  golden-baseline + parity v2 suites 54 passed.

## Acceptance disposition (unchanged in substance, re-proven at the new head)

AC1 **PARTIAL** — App.tsx still lazy-imports the subsystem pages and the fresh
build still ships their chunks (Goals 10.38 kB, Backlog 22.75 kB, DagRuns,
DagBuilder, Capabilities, Missions, Quotas, AuditLog, Containers, Schedules,
RSI, Memory, WorkItems, KnowledgeBase, Chat, Approvals, Attention, CLI, Docs);
`fullNav` = Home/Credentials/Settings (decision-1 compliant). Route/row removal
is #2274's burn authority (decision 7: deletion-last; replacement behavior
landed and proven in round 4). AC2/DoD, AC3, AC4, AC5 **PROVEN** as above.

---

# Verification round 6 (2026-12-15, this head f63d3f860e) — full independent re-verification, no tree changes

The verify/writer round re-executed every acceptance surface at HEAD
f63d3f860e (no check-*.log files in this round's job directory; no product or
test code added or changed — inventory-delta unchanged at backend +5).

## Executed evidence (all run this round at this head)

- **AC2/DoD, non-vacuously:** `node --test tests/ci/shell-boundary.test.cjs`
  5/5 (including the violating and dynamic-import negative fixtures); an
  independent out-of-tree fixture (`src/lib/Bad.tsx` importing
  `../packages/canvas/widget`) makes the gate **exit 1** naming the file, and
  the same tree without the import **exits 0**. `npm run build` (boundary
  gate first in the chain: package.json:8), `npm run lint` (package.json:10),
  `check:keyboard` green; ESLint `no-restricted-imports` present
  (eslint.config.js:86). Build ships DesignStudio 78.69 kB / DeckBuilder
  31.48 kB as separate package chunks.
- **AC3:** backend shell/degraded/composition suites — `pytest
  test_shell_package_contract.py test_degraded_mode_surface.py
  test_project_composition_routes.py test_project_composition.py
  test_composition_runtime.py -q` — **104 passed**; Playwright
  `e2e/package-mount-report.spec.ts` **3/3** against the spec-owned Vite
  server; authority chain inspected (`backend/main.py:115,157`
  `app.state.optional_routers` → `lib/packageMounts.ts:64-67` projection, no
  duplication).
- **AC4:** `check-frontend-no-bee-theme.py` OK; copy inspected: shell title
  "mAIstro's Workshop" (AppShell.tsx:141), "Workshop Agent" dock
  (WorkspaceAgentDock.tsx:46), `DEFAULT_CONDUCTOR_NAME = "mAIstro's Workshop"`
  (maistro/config/first_run.py:42).
- **AC5:** `check-workspace-retirement.py` — 89 entries match, 78 tolerated
  importers unchanged; canvas KEEP rows at `src/packages/canvas/` paths;
  ProjectComposition.tsx reuses `services.home_layouts` (one store behind
  Home and Project hosts — no second authority), no new store created.
- **AC1:** App.tsx still lazy-imports the subsystem pages and the fresh build
  still ships their chunks (Goals 10.38 kB, Backlog 22.75 kB, DagRuns,
  DagBuilder, Capabilities, Missions, Quotas, AuditLog, Containers,
  Schedules, RSI, Memory, WorkItems, KnowledgeBase, Chat, Approvals,
  Attention, CLI, Docs); `fullNav` = Home/Credentials/Settings. Dependency
  #2274 (burn-down owner) confirmed **open** in the dispatch snapshot.
- **Shared CI gates:** ruff check clean, ruff format 8024 files already
  formatted; mypy (AGENTS.md 7-package argv) clean in 1046 files;
  `check-suite-inventory.py` 21/21; typed-client (13 raw fetch / 46
  hand-typed, none new); **CI-exact vulture** (`check-vulture-baseline.py
  packages/*/src --min-confidence 60 --exclude '*/third_party/*'`) **exit 0**,
  1195 identities matched, base 0d811a2355eb — no ledger amendment needed;
  radon 124→124; reachability 75 unreachable / dispositions 28 groups OK;
  promotion-surface, shipped-surface-truth (--require-clean), retired-guidance
  (505 files), frontend-api-routes (207 call sites → 307 routes),
  merge-markers, doc-links, backlog-consistency (167 items),
  frontend-accessibility, secret-field-labels, design-model-egress (38
  modules / 4 pages) — all green. `check-m3e-conformance-exit.py` **exit 0**
  (epic exit-readiness waits on siblings #2549/#2551/#2554/#2558/#2274 —
  consistent with this lane's disposition).
- **Develop-synced content passes at this head:** parity/golden v2 suites 54
  passed; `test_unattended_effect_approval_refusal.py` 4 passed;
  `test_first_run.py` + `test_no_ungoverned_model_path.py` 16 passed.
- **Docker-harness differential argument (in lieu of a 5.7-min re-run):**
  `git diff 7609e44d2d HEAD -- packages/hive-conductor` is **empty** — the
  package is byte-identical to the head where the CI-exact docker e2e harness
  ran **269 passed, 0 failed, exit 0** (round 4), and the sync's only new
  runtime module (`governed_invocation.py`) is not in hive-conductor's import
  closure (grep over backend sources: no match).

## Acceptance disposition (unchanged in substance, re-proven)

AC1 **PARTIAL** — the end-state "no page compiled in that fails the test" is
blocked on open sibling issues, exactly as the issue's own dependency line
("Depends on #2861, #2551, #2274") assigns it: the route/chunk burn is
#2274's (open; shrink-only ledger, decision 7 deletion-last, replacement
behavior landed + browser-proven in round 4), and pattern picker / import /
export / widget registry product surfaces are #2861/#2863/#2864's. No
in-lane repair exists that does not duplicate another issue's authority.
AC2/DoD, AC3, AC4, AC5 **PROVEN** as above.

---

## Verification round 7 (2026-12-15, merged head e718da2583) — develop sync to 09ad85d61e resolved, fresh evidence

The previous block to resolve was the interrupted develop sync: the worktree
was mid-merge (MERGE_HEAD 09ad85d61e staged, two planning files from develop
already staged, one `ATTEMPT-RETRO.md` conflict). Resolved per house pattern
(this lane's round-6 retro primary, #2889 round-2 retro as a develop-lineage
appendix; full texts in git history at 09eabaf2ba / 09ad85d61e) and committed
as **e718da2583**. The merge changed nothing under `packages/` and nothing in
`quality/` (`git diff 09eabaf2ba HEAD -- quality/` empty; develop added none
since base 0d811a2355 — so the branch-vs-develop quality deltas remain this
branch's own documented ledger reconciliations, no rows lost or gained).

Re-executed at the merged head (no driver check-*.log files supplied —
again; no code changed, inventory-delta unchanged at backend +5):

- **AC2/DoD:** `node --test tests/ci/shell-boundary.test.cjs` **5/5**;
  fresh `npm run build` green (boundary gate first, package.json:8) with
  DesignStudio 78.69 kB / DeckBuilder 31.48 kB still shipping as separate
  package chunks.
- **AC3:** backend shell/degraded/composition suites **104 passed**
  (`test_shell_package_contract.py test_degraded_mode_surface.py
  test_project_composition_routes.py test_project_composition.py
  test_composition_runtime.py`); `e2e/package-mount-report.spec.ts`
  **3/3** against the spec-owned Vite server.
- **AC4/AC5:** `check-frontend-no-bee-theme.py` OK;
  `check-workspace-retirement.py` 89 entries match / 78 tolerated importers.
- **Shared CI gates:** ruff check clean + ruff format (8025 files already
  formatted); suite-inventory **21/21**; CI-exact vulture
  (`check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'`) **exit 0**, 1195 identities, base now 09ad85d61ee5 —
  no ledger amendment needed; merge-markers and doc-links green (the
  merged-in `docs/planning/epic-2889-slices.md` links all resolve).
- **AC1 remains PARTIAL, unchanged in kind:** the fresh build at this head
  still ships the subsystem chunks (Goals 10.38 kB, Backlog 22.75 kB,
  DagRuns 9.82, DagBuilder 20.89, Capabilities, Missions, Quotas, AuditLog,
  Containers, Schedules, Approvals, Attention, Chat, KnowledgeBase, RSI,
  Memory, WorkItems, CLI); the route/row burn stays #2274's authority and
  the remaining shell scope (pattern picker, import/export, widget registry)
  stays with #2861/#2863/#2864 per the issue's own dependency line.
  `packages/hive-conductor` is byte-identical to f63d3f860e
  (`git diff f63d3f860e HEAD -- packages/hive-conductor` empty), so the
  round-4 CI-exact docker harness evidence (269 passed / 0 failed) carries
  over. Hosted CI still has not concluded on any head of this branch
  (PR #2881 draft).
