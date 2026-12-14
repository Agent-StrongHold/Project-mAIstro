---
inventory-delta:
  packages/maistro-core/tests: +34
---
# 2827-fusion-diff-coverage-repair

Fourth repair round for #2827, on top of `2827-fusion-canonical-graph.md`,
`2827-fusion-ci-repair-round2.md`, and `2827-fusion-repair-round3.md`. The
+34 here close the CI coverage gate failure recorded at head `0266d0ff`:
the diff-coverage gate measured five fusion node files below the per-file
floor (90% lines / 80% branch arcs). The publish-set floor itself passed
(93% total); the gaps were the fan-out failure paths, the judge's governed
completion path, the merge-back's refusal paths, the test-run stage's pytest
boundary, and three propose branch arcs.

## Suite delta (+34)

`packages/maistro-core/tests` (+34):

- `test_fusion_fan_out.py` (new file, +7): a lane whose worktree cannot be
  created is recorded as a failed lane with its error, and a fan-out that
  launched nothing fails closed (`FusionFanOutFailed` with its reason and
  `lanes_launched`) instead of reporting an empty success — "there is no
  silent fan-out" (issue contract stage 1); the store-less launch reports
  the lane as admitted with no run id, so a lane can never be counted as
  launched without the canonical spine holding its child Run; a durable
  store that dies after admission leaves the lane failed with the admitted
  child Run id still on the spine (QUEUED); the worktree recovery path is
  exercised against real git (an already-existing lane directory is cleared,
  any stale registration dropped, and the worktree retried), and an
  unrecoverable git failure raises with the worktree path named.
- `test_fusion_test_run.py` (new file, +4): stage 2's pytest boundary —
  the suite runs inside the candidate's own worktree under the declared
  timeout (command shape pinned: `uv run pytest --timeout=… <discovered
  files>` with `cwd=worktree`); the verdict comes from the exit code while
  the counts come from the summary-word occurrences in the captured output
  (the node's documented simplified parsing); a hung suite is a failed
  candidate carrying the timeout, a crashed runner is a failed candidate
  carrying its reason, and no worktree means no runner may start at all.
- `test_fusion_judge.py` (+5): the governed completion path — a declared
  binding routes one model call through the canonical `model.chat` egress
  (asserted over the wire via a captured gateway POST: no lane identity in
  the payload the judge model sees, test results first), the model's scores
  set the ranking with per-file provenance intact, `fallback_used` stays
  False with the model named, and the required-test rule still applies;
  the governed call refuses without an effect authority or a binding id; the
  gateway endpoint comes from env first and refuses without a base URL; a
  non-object JSON judgment fails closed.
- `test_fusion_merge_back.py` (+15): stage 6's refusal paths — a new-file
  hunk over existing content and an ambiguous (multi-block) hunk are
  conflicts that leave the file untouched; merge-worktree resolution
  failures name the branch; the compare-and-swap fast-forward is a no-op
  when the branch already sits at the merge commit, refuses a vanished
  branch, refuses a branch that moved during merge-back (a real divergent
  lineage, never a forced update), and refuses a failed `git update-ref`
  without moving the branch; a failed merge commit carries its
  `CalledProcessError` cause; skipped/errored per-file statuses are counted,
  not dropped; the caller's node resolver owns child-node construction; the
  child-record rebuild walks non-target NodeRuns and fails closed without a
  completed outcome; no canonical spine falls back to the inline apply
  (child_run_id None); walker crashes (both the merge-back-failure and the
  generic-infrastructure shape) surface with the admitted child Run id
  stamped and the cause chained; and a child Run the walker terminalized as
  FAILED surfaces its recorded error while the child stays FAILED on the
  spine.
- `test_fusion_propose.py` (+3): determinism edge cases — a test result
  without a lane id is not attributed, a provenance block without a file
  path proposes nothing, and two candidates converging on one file merge
  into a single proposed file carrying both lanes' hunks and provenance
  (AC 4 per-file provenance).

All 34 are node-behavior tests over the fusion stage implementations; no
test asserts on wall-clock timing, and every refusal test names the refusal
in its assertion.
