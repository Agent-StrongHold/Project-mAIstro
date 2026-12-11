# ATTEMPT-RETRO — epic #27 slice 1 lane (turing-canonical-goal-persistence), merge-queue repair round

## What I tried
- Resolved the preserved develop-sync block in place: the worktree was mid-merge
  (MERGE_HEAD = `7375160644a6`); only conflict was the shared root
  `ATTEMPT-RETRO.md` (ours = this lane's retro, theirs = lane L878's). Restored
  the ours-side blob from the index (`git cat-file blob`, after a `2:` vs `:2:`
  redirect mistake briefly emptied the worktree file — index/HEAD were intact)
  and committed the merge (`def3c211af`). `git merge-base --is-ancestor
  origin/develop HEAD` → exit 0. No destructive git commands; no `--abort`.
- Verified the merged diff vs `origin/develop` adds only
  `docs/planning/epic-878-slices.{json,md}` (develop side) on top of this
  branch's slice-1 change — zero product-code delta from the merge.
- Re-ran the full battery at the merged head: `uv sync --locked --extra dev`;
  ruff check + format (7940 files clean); `pytest packages/maistro-turing -q`
  402 passed (goal-persistence file 19, #859 regressions
  test_state_scoping/test_scope_isolation/test_state 45); CI-exact 10-package
  mypy battery — no issues in 1213 files; vulture CI-exact
  `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1196 → 1196;
  radon ledger 124 → 124; reachability 75 unreachable unchanged;
  `check-suite-inventory.py --suite packages/maistro-turing/tests` matches 264;
  merge-markers, cross-package-imports, backlog consistency all ok.
- Read `goal_persistence.py` (730 lines) against the slice-plan acceptance
  criteria: canonical `maistro.goals.ScopedGoalStore` composition with
  fail-closed `_require_seam`/identity checks; capability-gated
  `ensure_cognitive_persistence_enabled`; `temporal_self_context` derives from
  Goal revisions/recorded transitions + provenance-carrying episodes
  partitioned by the Workspace's canonical Project tree (bounded BFS,
  `MAX_WORKSPACE_PROJECTS=32`); `verify_temporal_self_context` re-derives with
  windows ≥ candidate's and refuses forged/omitted/diverged via multiset diff.
- Independently re-proved the salvage-round regression pin in a throwaway
  worktree at `a787e1fd13` (old source + current test):
  `test_self_context_of_one_workspace_is_invisible_to_another` fails there with
  exactly `TypeError: temporal_self_context() got an unexpected keyword
  argument 'projects'`; throwaway removed afterwards.
- Appended this round's evidence to
  `docs/testing/inventory-notes/27-turing-canonical-goal-persistence.md`.

## What worked
- The merge resolution unblocked the develop-sync block with the branch's only
  real content intact; develop adds nothing that touches this slice.
- Every deterministic gate is green at the exact merged head — nothing was
  being masked by the conflict state.
- The two-Workspace isolation test is decisive: one principal in two
  Workspaces on one episodic store, partitioned by Project tree, with the
  cross-partition forgery refused; and it demonstrably fails on the pre-salvage
  source, so it pins the regression it names.

## What didn't
- No `check-*.log` files in this round's job directory either (the prior job's
  result.json shows its 5 deterministic checks all passed at `32ddc8fae8`, then
  the agent died on a gemini provider error) — validation was executed
  manually, as in the last three rounds.
- `integration-scope` on the merge queue is `in_progress`, not failed: per
  `.github/workflows/integration-scope.yml` it is an evidence aggregator that
  waits on required producers (docker-build et al.) and has repeatedly failed
  on runner starvation, not code. Not locally repairable; consensus is to
  re-run at the queue's exact head.

## What might work next
- Re-enqueue: this head is develop-synced and battery-green; the only open CI
  item is the integration-scope aggregator's own evidence window.
- Slice 2 (`turing-canonical-event-sensing`) per `docs/planning/epic-27-slices.md`.
- If a future round must touch `ATTEMPT-RETRO.md` across lanes again, expect
  the same both-modified conflict — resolve to the lane's own retro.
