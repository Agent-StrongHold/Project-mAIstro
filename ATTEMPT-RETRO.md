# Attempt retrospective — #2862 core.host / core.shell split (verification round 7, writer)

## What I tried
- Resolved the named previous block: the worktree was mid-merge (MERGE_HEAD 09ad85d61e = origin/develop tip; two planning files already staged; one ATTEMPT-RETRO.md conflict, both sides per-lane retros). Resolved per house pattern (this lane's round-6 retro primary, #2889 round-2 retro as develop-lineage appendix; full texts preserved in git history at 09eabaf2ba / 09ad85d61e) and committed the merge as e718da2583. Verified the merge changed nothing under packages/ and nothing in quality/ (`git diff 09eabaf2ba HEAD -- quality/` empty; `git diff 0d811a2355 09ad85d61e -- quality/` empty — develop added no ledger rows since base, so the branch-vs-develop numstat deltas are this branch's own documented reconciliations, no rows lost).
- Re-ran the acceptance battery at merged head e718da2583 (no driver check-*.log files supplied — job dir has only dispatch-context.json/events.jsonl/manifest.json/state.json/prompt.txt): node --test tests/ci/shell-boundary.test.cjs 5/5; fresh npm run build green (DesignStudio 78.69 kB / DeckBuilder 31.48 kB package chunks); backend shell/degraded/composition suites 104 passed; e2e/package-mount-report.spec.ts 3/3; check-frontend-no-bee-theme.py OK; check-workspace-retirement.py 89 entries / 78 tolerated importers; ruff check + format --check clean (8025 files); check-suite-inventory.py 21/21; CI-exact vulture exit 0 (1195 identities, base 09ad85d61ee5 — no amendment); check-merge-markers.py + check-doc-links.py green (merged-in epic-2889-slices.md links resolve).
- Updated 2862-VALIDATION.md (round-7 record) and docs/testing/inventory-notes/2862-core-shell-boundary.md (round-7 record); committed.

## What worked
- The salvage-then-verify sequence: conflict resolved in place (no destructive git), merge committed, worktree clean; every in-lane criterion re-proven with executed commands at the new head.
- Ledger-differential discipline: byte-identity of packages/hive-conductor vs f63d3f860e (`git diff f63d3f860e HEAD -- packages/hive-conductor` empty) carries the round-4 CI-exact docker harness evidence (269 passed / 0 failed) forward without a duplicate run.

## What didn't
- AC1's end-state ("no page compiled in that fails the test") remains unmet by fresh executed build evidence: the build at e718da2583 still ships Goals 10.38 kB, Backlog 22.75 kB, DagRuns 9.82, DagBuilder 20.89, Capabilities, Missions, Quotas, AuditLog, Containers, Schedules, Approvals, Attention, Chat, KnowledgeBase, RSI, Memory, WorkItems, CLI chunks. The burn is #2274's (open; shrink-only ledger; ADR-120326-b51e decision 7 deletion-last); pattern picker/import/export/widget registry stay with #2861/#2863/#2864. No in-lane repair exists that does not duplicate another issue's authority.
- Hosted CI has still not concluded on any head of this branch (PR #2881 draft); local green is not integration approval.

## What might work next
- #2274 (or the campaign owner) burns the subsystem-page retirement rows; routes/chunks then drop out, completing AC1. Hosted CI run on e718da2583/PR #2881.
- Siblings #2861/#2863/#2864 deliver pattern picker / import/export / widget registry; #2549/#2551/#2554/#2558 own the M3-E exit-readiness rows (check-m3e-conformance-exit confirms they are the waiters).

### Develop lineage (09ad85d61e, #2889 decomposition repair round 2 — preserved from the merge conflict)
- Full retro as it landed on develop: resolved the stale mid-merge state per house pattern (commits 683040f48a/8bb5b86db7), re-validated the epic-2889 slice plan (7 slices, JSON+MD contract, ruff, doc-links 4026 files/0 broken, fitness pytest 13 passed), re-verified every cited ADR/src path against reachable production code (`protocols/coins.py:67`, `runs/admission.py:85`, no `graph/admission.py`, no `fleet_ops` in packages/*/src).

### Prior-lane round-6 retro (09eabaf2ba — full text in git history)
- Round 6 re-verified the whole battery at f63d3f860e (boundary gate + non-vacuity probe, 104 backend, 3/3 browser, all shared gates, docker-harness differential); AC1 end-state blocked on #2274; hosted CI unconcluded.
