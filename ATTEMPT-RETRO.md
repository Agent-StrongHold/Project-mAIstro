# ATTEMPT-RETRO — lane L8, issue #8 decomposition, repair round

## What I tried
- Found the prior attempt's deliverable already committed (6a61a31d70: two new
  docs `docs/planning/epic-8-slices.md` + `epic-8-slices.json`) but the worktree
  left mid-merge: `MERGE_HEAD=5d9a3e73b1` with an `ATTEMPT-RETRO.md` both-added
  conflict. Resolved in place (union of L8 + L905 retros), committed the merge.
- Completed the develop sync to the lane's declared base: `git fetch origin`
  (rate limit cleared) → merged `origin/develop` 574e7ddd04; only conflict was
  again `ATTEMPT-RETRO.md` (develop side carried the L948 retro) — resolved to a
  union of all three lanes' retros; all sibling slice plans merged clean.
- Validated the deliverable rather than trusting it: JSON contract (7 items,
  exact {slug,title,p} keys, unique kebab slugs, P0–P2); MD 7 slices with Scope +
  Acceptance criteria + Depends-on, MD↔JSON same order/slugs/priorities; 37/37
  cited substrate files exist; ADR statuses match claims (a9c4 Accepted, 8c2d
  Proposed, e4bb Proposed, SPEC-282 Proposed); `git diff 47fe63e702 574e7ddd04
  -- packages/ scripts/ alembic/ pyproject.toml .github/` is EMPTY (substrate
  claims hold at synced head); issue #8 body from dispatch-context.json maps to
  all 7 slices (exit conditions, ten epics, 21 EVENTUALLY leaves, reclassifications).
- Gates: check-doc-links.py 0 broken; check-backlog-consistency.py OK (167);
  check-adr-index.py OK; ruff check + format --check clean. Added one
  provenance-addendum bullet to the MD reconciliation notes. No tests added → no
  inventory note required.

## What worked
- Salvage-first: the deliverable commit survived; completing the two merges (in
  place, no resets) restored a clean tree on the declared develop base.
- `git show :1:/:2:/:3:` stage extraction made the retro conflict a deterministic
  union instead of marker surgery.
- Product-code identity check (empty diff over code paths) proved the plan's
  baseline claims without any GitHub API call (rate-limit safe).

## What didn't
- `check-suite-inventory.py` fails: collection errors in `extensions/reference-*`
  suites needing `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1` — pre-existing, env-dependent,
  unreachable from a docs-only diff; recorded, not fixed.
- Child-issue open/closed states (#783 open, 19 EVENTUALLY leaves, etc.) are not
  re-verifiable from this job's dispatch-context (issue #8 body only) and GitHub
  REST was rate-limited before; the MD already scopes those as plan-time captures
  and makes slices re-derive evidence from the tree.

## What might work next
- Supervisor validates `docs/planning/epic-8-slices.json` and seeds the 7 slices
  into the backlog; epic owner reviews the PR. Critical path is Slice 1
  (m4-gate-a-acceptance, P0): epic-level certification of #21 on landed substrate.
- If a re-verification round is required: re-run the GraphQL state capture and
  refresh the MD's baseline table; re-check `git diff <plan-baseline> origin/develop
  -- packages/ scripts/` before trusting any line ref.
