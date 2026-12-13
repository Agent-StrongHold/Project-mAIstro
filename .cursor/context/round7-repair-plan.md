# Round 7 repair plan — issue #2827 (L2827), head 81ecc50aea (after develop sync)

## Snapshot (frozen)
- Branch auto-2827-2827-best-of-n-fusion-as-a; develop base 48254f8d24 merged as 81ecc50aea (only ATTEMPT-RETRO.md conflicted; resolved L2827-primary + labeled #2869 appendix).
- Deterministic verify driver (job 255a25e584) at ee8ad91bc1: all gates passed (ruff, format, fusion tests 152, parity, suite inventory) — verdict NEEDS-REPAIR from 5 executed-probe findings. My job: repair those 5, no scope beyond.

## Repairs (each maps to a verifier finding)
1. F1 data-flow disconnect (test_run→judge→propose→decide) — fix within the canonical
   by-field-name immediate-predecessor merge (executor untouched):
   - FusionTestRunOut gains `candidates` (lane_id/run_id/worktree_path/test_results dump
     + diff_summary/file_changes passed through from lane outputs).
   - FanOutLane gains `outputs` captured from the child run's last Mapping result.
   - FusionJudgeOut gains `test_results` forwarded from candidates; offline ranking emits
     per-file provenance from candidates' file_changes (hunks passed through, never invented).
   - FusionProposeIn gains judge_model/rubric_used/blind_judgment/fallback_used (fill by
     name from judge out); judge_metadata reads them; FusionProposeOut gains top-level
     `ranked_candidates` so decide fills by name.
2. F2 blind-judge leak — `_anonymized_candidates` scrubs lane_id/run_id keys and lane-id
   occurrences in remaining string values (output/error) of test_results.
3. F3 merge_back path traversal — containment check on resolved path vs resolved worktree
   root; refused hunks return status="error" (never write outside).
4. F4 parser + fail-open — regex pytest summary parsing (`(\d+) (passed|failed|errors?)`),
   total=sum; `_required_tests_passed` fails CLOSED (missing/empty test_results → False).
5. F5 fan-out — total_budget_seconds enforced via asyncio.timeout per lane + budget-exhausted
   lanes recorded; template lane graphs receive launch inputs (brief/pack_id/lane_id/
   worktree_path) recorded in admission provenance (durable_graph_launch inputs=) and passed
   to run_durable_graph(inputs=); default lane node resolver resolves the node's own kind
   via get_node(spec.node_type); launched counts only non-failed child runs.

## Tests
- test_fusion_test_run: fix "3 passed"→3 parsing assertion; add warning/"error" non-inflation
  + candidates emission test.
- test_fusion_judge: add real TestResult.model_dump() leak probe; offline provenance;
  fail-closed required tests; out.test_results forwarding.
- test_fusion_fan_out: launch inputs recorded on admission (require_admitted_launch_state
  passes), outputs capture, budget enforcement, failed-run not counted as launched.
- test_fusion_propose: judge_metadata from top-level fields; out.ranked_candidates.
- test_fusion_merge_back: ../escape + absolute path refused, nested path ok.
- test_fusion_crash_recovery: answer names hunk indexes only (no content); pipeline produces
  content via a registered transform.alias_keys lane template — content provenance flows
  proposal → decide join → merge-back.
- Inventory notes for any count changes; full gate battery after.
