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
