---
inventory-delta:
  packages/maistro-core/tests: +19
---
# 2827-fusion-stage-wiring-and-fail-closed-repairs

Round-7 repair of #2827, addressing the verifier's five executed-probe
findings (stage 2→3→4→5 data-flow disconnect, blind-judge lane-identity leak,
merge-back path traversal, substring test-count parsing + fail-open
required-test default, fan-out budget/inputs/launched-count gaps). The
repairs pin the fixed behavior with new tests.

## Suite delta (+19)

`packages/maistro-core/tests` (+19, node IDs measured by
`check-suite-inventory.py` at 21072 expected → 21091 collected):

- `test_fusion_test_run.py` (+2): `test_test_run_counts_come_from_numbers_not_substrings`
  ("3 passed" parses as 3; a warning's "error" is not a failed test) and
  `test_test_run_emits_judge_shaped_candidates` (stage 2 emits `candidates`
  carrying lane metadata, the TestResult dump, and the lane's recorded work
  content — the field the canonical by-name merge hands to fusion.judge).
- `test_fusion_judge.py` (+5): `test_judge_prompt_is_blind_to_real_test_result_payloads`
  (a real `TestResult.model_dump()` — plus string and list-shaped records —
  leaks no lane_id/run_id/worktree path into the judge prompt),
  `test_untested_candidate_cannot_outrank_a_tested_one` (missing/verdict-less
  test results fail closed), `test_offline_ranking_carries_the_lanes_recorded_file_provenance`
  (the offline ranking passes through the lane's file_changes/hunks, inventing
  nothing), `test_offline_provenance_refuses_malformed_lane_records` and
  `test_offline_provenance_ignores_a_non_list_file_changes_record` (malformed
  lane records contribute no provenance).
- `test_fusion_propose.py` (+2): `test_judge_metadata_reads_the_judge_stages_top_level_fields`
  (metadata from the judge output's own fields, not `candidates[0]`) and
  `test_output_carries_the_ranking_for_the_decide_stage` (top-level
  `ranked_candidates` output for the decide stage's by-name input merge).
- `test_fusion_merge_back.py` (+4): hunk paths that escape the merge worktree
  via `..`, via a symlink, or via an absolute path are refused without
  writing, and a legitimate nested path still applies.
- `test_fusion_fan_out.py` (+5): a FAILED child Run is not counted as
  launched (template-less fan-out of failing lanes fails the stage), lane
  launch inputs are recorded on the admitted Run (durable launch-state
  contract) and the lane's terminal output is captured, an exhausted
  `total_budget_seconds` budget records the lane without launching it, a
  lane overrunning its budget share fails the lane, and the default lane
  node resolver / output-capture helpers resolve by kind or fail closed.

Existing tests updated in place (no count change): the "3 passed" parsing
assertion in `test_fusion_test_run.py` (was enshrining the substring count of
1), and `test_fusion_crash_recovery.py`'s accepted-hunk replay now names only
hunk index/decision in the HITL answer — the content is asserted to come
from the pipeline-produced proposal (lane → test_run → judge → propose →
decide → merge-back), replacing the answer-injected content that masked the
stage-2→3 disconnect.
