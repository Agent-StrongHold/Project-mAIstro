# Attempt retrospective — #2862 core.host / core.shell split (develop-sync + validation round 5)

## What I tried
- Diagnosed the blocked start: the prior attempt died at the provider layer mid-merge (MERGE_HEAD 5fe850ae09 staged, single conflict in `ATTEMPT-RETRO.md`), after a no-op provider-error attempt at 96c5046195. Backed up both retro sides + index to `../salvage-2862/` before touching anything.
- Salvaged in place: resolved `ATTEMPT-RETRO.md` preserving both retros (this lane primary, #2888 decomposition round as develop-lineage appendix), committed the staged merge as 13808aca7c. No reset/clean/restore.
- Completed the develop sync to the lane base: `git merge origin/develop` (0d811a2355, #2897) — only `ATTEMPT-RETRO.md` conflicted again (L2886's retro landed on develop); resolved the same way, committed as 45538b3506. Ledger-drift check: the merges changed nothing in `quality/` (`git diff 13808aca7c 45538b3506 -- quality/` empty); branch-vs-develop quality deltas are this branch's own documented pages→packages reconciliations (f55f1f90e7).
- Re-validated every #2862 acceptance surface at the merged head (no driver check-*.log files supplied): boundary test 5/5 + out-of-tree negative probe (violation → exit 1 naming `src/lib/Bad.tsx`, clean → exit 0); `npm run build`/`lint`/`check:keyboard` green; Playwright `package-mount-report.spec.ts` 3/3; backend shell/degraded/composition suites 104 passed; bee-theme OK; retirement 89 entries OK.
- Re-ran the shared CI gates against the merged develop content: ruff check/format clean (8024 files), mypy (AGENTS.md argv) clean (1046 files), suite-inventory 21/21, typed-client none new, merge-markers/doc-links/backlog OK, **CI-exact vulture exit 0** (1195 identities, base 0d811a2355eb — no amendment needed); merged-in suites pass (`test_unattended_effect_approval_refusal.py` 4, parity/golden v2 54).
- Updated `2862-VALIDATION.md` + `docs/testing/inventory-notes/2862-core-shell-boundary.md` with the round-5 record (inventory-delta unchanged at backend +5 — no tests added).

## What worked
- Salvage-first: the mid-merge index was recoverable without any destructive git operation; both merges committed cleanly once the per-lane scratch file was resolved by the established appendix convention.
- The #2862 surface is untouched by the sync (`packages/hive-conductor/` unchanged by the merges), and every round-4 green gate stayed green at the merged head — evidence in `2862-VALIDATION.md` (round 5 section) and the inventory note.
- AC2/DoD proven non-vacuously at this head (positive + negative boundary probes); AC3 has both Python (104) and browser (3/3) evidence; AC4/AC5 gates pass; AC1 remains honestly PARTIAL (subsystem chunks still ship; nav is Project-first; burn is #2274's authority).

## What didn't
- No durable merge has ever come from this lane: PR #2881 is still a draft and hosted CI has not concluded on any head of this branch — local green is not integration approval.
- AC1's end-state ("no page compiled in that fails the test") cannot complete in this lane: route/row removal is #2274's migration-inventory burn, which this lane is not permitted to do (decision 7: deletion-last).

## What might work next
- #2274 (or the campaign owner) burns the subsystem-page retirement rows; routes/chunks then drop out, completing AC1.
- Hosted CI re-run on 45538b3506 (or its eventual PR head); sibling issues #2861/#2863/#2864 deliver pattern picker / import/export / widget registry as product surfaces.

### Develop lineage (5fe850ae09, #2888 decomposition round — preserved from the merge conflict)
- Prior lane's retro (#2888 decomposition): grounded the epic-2888 plan in reachable evidence (ADR-027/SPEC-018 Deferred status, `_crypto.py` `_PATHS:50-58` lacking a Lightning path, `protocols/coins.py:67` CoinLedger boundary, repo-wide grep proving no Lightning runtime code); wrote `docs/planning/epic-2888-slices.md` + `.json` (7 slices); validated with doc-links (0 broken), ruff check/format.

### Develop lineage (0d811a2355, #2886 run-scoped approval round — preserved from the merge conflict)
- L2886's full retro as it landed on develop: develop sync to 5fe850ae09, grounded issue #2886 in PR #2879's run-scoped context, produced ADR-121426-1c9d (`docs/adr/ADR-121426-1c9d-run-scoped-approval-decision.md`) with the governed_invocation refusal test, inventory note + scratch files recorded on develop.
