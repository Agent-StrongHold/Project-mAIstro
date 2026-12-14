---
inventory-delta:
  packages/maistro-core/tests: +9
  packages/hive-conductor/backend/tests: +1
---
# 2827-fusion-repair-round3

Third repair round for #2827, on top of `2827-fusion-canonical-graph.md` and
`2827-fusion-ci-repair-round2.md`. The +10 here close the three criteria the
prior rounds left without production-reachable evidence: stage 6's merge
shape, the worksurface/API parity surface, and crash recovery.

## Suite delta (+10)

`packages/maistro-core/tests` (+9):

- `test_fusion_merge_back.py` (+5): the merge worktree is resolved from
  `target_branch` (`git worktree add --detach`) and the branch is
  fast-forwarded to the merge commit with a compare-and-swap
  `git update-ref` — the seed-default scratch root is ignored as a merge
  target (stage 6 applies to the Project's branch, not to a scratch
  directory); partial hunks on one file all apply (line-anchored content
  replacement replaces the whole-file `@@ -1,N +1,M @@` patch that could
  never merge two edits to one file); a new-file hunk creates the file on
  the branch; a hunk whose old content matches nothing is a conflict, not a
  silent skip; with the durable store wired the merge-back child Run is
  walked by the canonical executor (`run_durable_graph`), carrying its own
  completed NodeRun on the spine instead of a hand-settled status.
- `test_fusion_decide.py` (+1): a resumed Attention answer joins the
  proposal hunks it decided on — the accepted work order merge-back
  receives carries `old_content`/`new_content`/`candidate_lane_id` from the
  proposal, so stage 6 can apply what the human actually accepted.
- `test_fusion_propose.py` (+1): `FusionProposeOut.proposed_files` rides the
  output flat so the canonical executor's downstream input merge can fill
  decide's `proposed_files` input by name — without it the Attention payload
  and merge-back's work order are empty in the seed DAG.
- `test_fusion_crash_recovery.py` (new, +2): the fusion DAG executes through
  `run_durable_graph` over the canonical spine and pauses at the human
  decision — the mid-fusion process-loss point. Recovery (resume with the
  recorded answer) re-enters only the paused stage, and nothing undecided is
  ever applied (all-defer answer: the branch tip never moves; an accepted +
  rejected answer: exactly the accepted hunk lands, merge-back is a
  completed canonical child Run, and the throwaway merge worktree is
  cleaned up) (#2827 AC 1/AC 7).

`packages/hive-conductor/backend/tests` (+1):

- `test_fusion_factory_surface_parity.py` (new): worksurface/API parity
  (AC 6). The worksurface registry draws the fusion seed from the substrate
  registry (`list_seeds_for("factory_fusion")`), so both doors resolve one
  registered descriptor: the worksurface seam (`run_registered_dag`) and the
  API door (`POST /v1/schedules/{id}/run` → `fire_now` → the schedule
  admitter, consumed by the durable Graph traversal
  `recover_stranded_registered_dag_runs`, the recovery owner of multi-node
  schedule Runs). Parity is structural — same template identity
  (id/version/content hash), same executed stage chain, same terminal
  disposition (paused at decide, merge-back never started) — with each door's
  own admission provenance (AC 5: no write reaches the Project's branch
  before the decision, from either surface).
