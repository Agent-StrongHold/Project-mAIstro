## What I tried
- Salvaged #2862 at f55f1f90e7 with an unfinished develop merge (fb5ff64db2); backed up worktree/index diffs and both retrospective sides outside the worktree before resolving.
- Froze scope in 2862-VALIDATION.md; inspected the existing shell registry, boundary checker, App routes, mount projection and adjacent backend/browser tests.
- Read accepted ADR-120326-b51e and cutover P0.6; retained incoming merge changes unchanged. Earlier retros remain in both merge parents and external backups.
- Ran node boundary fixtures, targeted uv pytest, ruff, inventory/retirement/branding/egress/secret/merge-marker gates; npm build/lint and Playwright mount tests. Detailed results: 2862-VALIDATION.md.
- Corrected docs/testing/inventory-notes/2862-core-shell-boundary.md: lazy chunks do not prove minimal shell ownership. No tests added and no new ledger edits.

## What worked
- git merge-base --is-ancestor MERGE_HEAD origin/develop returned 0: this is an interrupted develop sync, not unrelated new implementation to invent.
- The only unresolved path was ATTEMPT-RETRO.md; staged product changes were preserved.
- Backend: 14 mount/degraded tests + 23 moved-page/setup tests passed. Browser: 3 mount tests passed. Boundary fixtures: 5 passed.
- npm build/lint passed; actual npm build with a temporary forbidden-import probe failed with the expected named violation, probe removed in finally.
- ruff check/format passed; suite inventory 21/21, 41467 identities; retirement 89 entries; branding/egress/secret/merge-marker gates passed.

## What didn't
- Initial git status reported "UU ATTEMPT-RETRO.md"; repeated provider failures left the prior merge unfinished.
- No check-*.log files exist in the assigned job directory; prior green claims cannot stand in for fresh validation.
- First npm invocation used repository root: "ENOENT: no such file or directory" for package.json; reran successfully from packages/hive-conductor/frontend.
- App.tsx:27-51 still imports subsystem pages; AppShell.tsx:42-110 registers permanent primary destinations. ADR-120326-b51e decision 1 forbids this; the build still emits subsystem chunks. AC1 is partial, not complete.
- Full Docker/live-stack acceptance and exhaustive branding/authority equivalence were not executed this round; no MERGE-READY claim.

## What might work next
- Use the committed 2862-VALIDATION.md evidence to continue from this salvage, rather than repeating the provider-failed runs or trusting historical green claims.
- Complete contextual module migration using the existing Project registry/composition service; do not delete routes before replacement proof (ADR decision 7).
- Revalidate the integrated shell, not only manifest shape or static boundary fixtures.
