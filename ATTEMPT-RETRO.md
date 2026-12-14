# Attempt retrospective — #2862 core.host / core.shell split (validation round)

## What I tried
- Validated all CI gates at HEAD 7609e44d2d (repair round 4): ruff, mypy (1046 files), typed-client, bee-theme, workspace-retirement (89 entries), suite-inventory (21/21), design-egress, secret-field-labels, merge-markers, doc-links, vulture baseline (1195 matched).
- Re-ran shell boundary gate: `npm run build` green (tsc×2 + boundary + vite); `node --test tests/ci/shell-boundary.test.cjs` 5/5; boundary check on actual source passes.
- Verified package contributions: Canvas package (DesignStudio 78.69 kB, DeckBuilder 31.48 kB) ships as separate chunks via `packageRegistry.ts`; `PackageMountGate` renders honest "requires package" state.
- Ran backend contract suites: `test_shell_package_contract.py` + `test_degraded_mode_surface.py` 14 passed; composition runtime suites 90 passed.
- Ran frontend e2e: `package-mount-report.spec.ts` 3 passed (unmounted→gate, /decks→gate, mounted→page).
- Confirmed branding retirement: `check-frontend-no-bee-theme.py` passes.

## What worked
- Shell boundary enforcement is a build error (DoD met): gate runs in both `npm run build` and `npm run lint`, backed by fixture-pinned node:test suite.
- Canvas package extraction complete: no shell file imports `src/packages/**` outside `packageRegistry.ts`.
- Mounted-package report reaches shell via `lib/packageMounts.ts` projecting host's `/health` `optional_routers`; unmounted state renders honestly.
- All CI gates green; vulture baseline matches (no unbanked identities).
- Project-first nav + contextual composition landed (repair round 4): `fullNav` = Home/Credentials/Settings; `ProjectComposition.tsx` + `ProjectHost.tsx` wired to existing backend authority.

## What didn't
- AC1 "no page compiled in that fails the test 'nearly every user needs this'" remains PARTIAL: App.tsx still lazy-imports ~22 subsystem pages (Goals, Backlog, DagRuns, Missions, etc.) and they compile to chunks; `AppShell` registers no permanent subsystem nav rows (decision 1 compliant), but routes exist and chunks ship.
- Pattern picker, import/export, widget registry shell scope deferred to sibling issues #2861/#2863/#2864 (documented in inventory notes).
- Route retirement for subsystem pages blocked on #2274 burning migration-inventory rows (decision 7: deletion-last, replacement proven this round).

## What might work next
- #2274 (or campaign owner) burns retirement rows for subsystem pages; their routes/chunks then drop out, completing AC1.
- Sibling issues deliver pattern picker (#2861), import/export (#2863), widget registry (#2864) as product surfaces.
- No code changes needed in this branch; the split mechanism and boundary enforcement are complete.

### Develop lineage (5fe850ae09, #2888 decomposition round — preserved from the merge conflict)
- Salvaged the mid-merge state left by the provider-errored prior attempt (MERGE_HEAD 5fe850ae09, staged auto-merges intact): resolved the single conflicted file (`ATTEMPT-RETRO.md`, per-lane scratch) and committed the merge. No reset/clean/restore.
- Prior lane's retro (#2888 decomposition lane, auto-2888): read the full dispatch context; grounded the plan in reachable evidence (ADR-027/SPEC-018 Deferred status, `packages/maistro-core/src/maistro/identity/_crypto.py` `_PATHS:50-58` lacking a Lightning path, `protocols/coins.py:67` CoinLedger boundary, repo-wide grep proving no `lnd|keysend|lightning|bip322|lnrpc` runtime code); wrote `docs/planning/epic-2888-slices.md` + `.json` (7 slices, dependency order, exact `{slug,title,p}` schema); validated with doc-links (0 broken), ruff check/format.
- That lane's lesson kept: every gap claim in the decomposition cites a verified file:line; the first draft's wrong `_crypto.py` line number (`:26` → `:20-24`) was caught by re-checking before commit.

### Develop lineage (0d811a2355, #2886 run-scoped approval round — preserved from the merge conflict)
- L2886's full retro as it landed on develop (readable in git history at `0d811a2355`): develop sync to 5fe850ae09 (interim ATTEMPT-RETRO stub resolved), grounded issue #2886 in PR #2879's run-scoped context, produced the owner decision ADR-121426-1c9d (`docs/adr/ADR-121426-1c9d-run-scoped-approval-decision.md`) with the governed_invocation refusal test (`packages/maistro-core/tests/capabilities/test_unattended_effect_approval_refusal.py`), inventory note + scratch files (COMPLETED.md, find_approval_location.md) recorded on develop.
