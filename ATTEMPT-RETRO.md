# Attempt retrospective — #2862 core.host / core.shell split (verification round 6, writer)

## What I tried
- Verified the worktree clean at the exact assigned head f63d3f860e (git log/status); read issue #2862 + dispatch context (no driver check-*.log files supplied — again), prior result.json (rate-limited no-op), 2862-VALIDATION.md rounds 1–5, inventory note, ADR-120326-b51e decisions 1/7, and confirmed dependency #2274 (burn-down owner) is OPEN in the snapshot.
- Re-executed the whole acceptance battery at this head myself: node --test shell-boundary 5/5 + independent out-of-tree non-vacuity probe (violation → exit 1 naming src/lib/Bad.tsx, clean → exit 0); npm run build/lint/check:keyboard green (boundary gate first in both chains, package.json:8,10; ESLint rule eslint.config.js:86); backend shell/degraded/composition suites 104 passed; Playwright package-mount-report 3/3; bee-theme + workspace-retirement (89 entries) OK; ruff check/format, mypy (1046 files), suite-inventory 21/21, typed-client, merge-markers, doc-links, backlog, a11y, secret-field-labels, design-egress, retired-guidance, frontend-api-routes, promotion-surface, shipped-surface (--require-clean), radon 124→124, reachability+dispositions all green; CI-exact vulture exit 0 (1195 identities, base 0d811a2355eb — no amendment); check-m3e-conformance-exit exit 0; parity/golden v2 54 passed, unattended-effect 4, first_run/no-ungoverned 16.
- Docker-harness differential instead of a 5.7-min re-run: `git diff 7609e44d2d HEAD -- packages/hive-conductor` is EMPTY (byte-identical to the head where the CI-exact harness ran 269/0/exit 0) and the sync's governed_invocation.py is not in hive's import closure.
- Updated 2862-VALIDATION.md + inventory note with the round-6 record; committed. No code or tests changed (inventory-delta unchanged: backend +5).

## What worked
- Every in-lane criterion re-proven fresh at this head with executed commands; AC2/DoD proven non-vacuously (positive + negative fixtures + out-of-tree probe); AC3 has Python (104) + browser (3/3) evidence; AC4/AC5 gate-backed with copy/authority inspection.
- The differential argument keeps the 269-test docker evidence valid without a costly duplicate run (byte-identical package + import-closure grep).

## What didn't
- AC1's end-state ("no page compiled in that fails the test") remains unmet by executed build evidence: the fresh build still ships subsystem chunks (Goals 10.38 kB, Backlog 22.75 kB, DagRuns, DagBuilder, …). The burn is #2274's (open; shrink-only ledger; ADR decision 7 deletion-last; replacement behavior landed + browser-proven in round 4); pattern picker/import/export/widget registry stay with #2861/#2863/#2864. No in-lane repair exists that does not duplicate another issue's authority.
- Hosted CI has still not concluded on any head of this branch (PR #2881 draft); local green is not integration approval.

## What might work next
- #2274 (or the campaign owner) burns the subsystem-page retirement rows; routes/chunks then drop out, completing AC1.
- Hosted CI run on f63d3f860e/PR #2881; siblings #2861/#2863/#2864 deliver the remaining shell scope; #2549/#2551/#2554/#2558 own the M3-E exit-readiness rows (check-m3e-conformance-exit confirms they are the waiters).

### Develop lineage (5fe850ae09, #2888 decomposition round — preserved from the merge conflict)
- Prior lane's retro (#2888 decomposition): grounded the epic-2888 plan in reachable evidence (ADR-027/SPEC-018 Deferred status, `_crypto.py` `_PATHS:50-58` lacking a Lightning path, `protocols/coins.py:67` CoinLedger boundary, repo-wide grep proving no Lightning runtime code); wrote `docs/planning/epic-2888-slices.md` + `.json` (7 slices); validated with doc-links (0 broken), ruff check/format.

### Develop lineage (0d811a2355, #2886 run-scoped approval round — preserved from the merge conflict)
- L2886's full retro as it landed on develop: develop sync to 5fe850ae09, grounded issue #2886 in PR #2879's run-scoped context, produced ADR-121426-1c9d (`docs/adr/ADR-121426-1c9d-run-scoped-approval-decision.md`) with the governed_invocation refusal test, inventory note + scratch files recorded on develop.

### Develop lineage (09ad85d61e, #2889 decomposition repair round 2 — preserved from the merge conflict)
- Full retro as it landed on develop: resolved the stale mid-merge state per house pattern (commits 683040f48a/8bb5b86db7), re-validated the epic-2889 slice plan (7 slices, JSON+MD contract, ruff, doc-links 4026 files/0 broken, fitness pytest 13 passed), re-verified every cited ADR/src path against reachable production code (`protocols/coins.py:67`, `runs/admission.py:85`, no `graph/admission.py`, no `fleet_ops` in packages/*/src). Noted driver check-*.log files absent from that job dir too.
