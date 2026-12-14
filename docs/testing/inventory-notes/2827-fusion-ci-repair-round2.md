---
inventory-delta:
  packages/maistro-core/tests: +9
---
# 2827-fusion-ci-repair-round2

CI-repair round for #2827 on top of `2827-fusion-canonical-graph.md`: the
+9 here are the tests this round adds, on top of that note's recorded +56.

The round's non-test work removes genuinely dead output/input fields from the
fusion nodes so the vulture exact-debt-ledger passes against the trusted base
without a grant (the 33 banked fusion identities were unauthorized from
develop; eliminating the identities and pruning the rows is the only
mechanically available repair). Assertions that pinned the removed fields were
updated with the nodes, not deleted.

## Suite delta (+9)

- `test_fusion_propose.py` (new) — 5 collected: the PURE propose stage
  replays byte-identically with a content-derived proposal id (AC 1 — the id
  is no longer minted from `uuid.uuid4()`); differing inputs mint differing
  ids; every proposed hunk carries lane + judge provenance (AC 4); stage-2
  test results reach the proposal indexed by lane (AC 3); `max_candidates`
  bounds the ranked set.
- `test_fusion_merge_back.py` (new) — 3 collected: without a canonical run
  store the node applies hunks directly with no child Run; with one, the
  merge-back is admitted as a canonical child Run of the fusion Run with the
  merge plan (proposal id, target branch, files, hunk count) in its
  provenance and settles COMPLETED with the merge outcome (stage 6); a merge
  conflict raises per the strategy and terminalizes the child Run as FAILED
  with the failing child's id carried on the exception.
- `test_idempotent_replay_conformance.py::test_fusion_test_run_replay_is_stable`
  — +1 collected: turns the hollow `fusion.test_run` entry in the IDEMPOTENT
  sweep's covered set into a real conformance case (the stage-2 runner's
  recorded verdicts replay byte-identically through its deterministic
  absent-worktree paths; the subprocess path's stability stays a runner-owned
  concern and is recorded as residual).
