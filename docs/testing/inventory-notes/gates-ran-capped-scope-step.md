---
inventory-delta:
  tests/: +5
---
# gates-ran-capped-scope-step

Five tests added to `tests/test_gates_ran_publisher_contract.py` when the gates-ran
workflow's capped-scope measurement moved from inline Python heredocs to a
`github-script` step. Nothing was removed or moved between suites, so there is no
compensating change hidden in this number.

- `test_capped_scope_measurement_is_a_checked_in_script_step_not_inline_python` pins the
  step's shape: a `github-script` step with no `run:` body and no heredoc anywhere in
  the workflow.
- `test_a_capped_list_is_replaced_by_the_full_git_diff_of_both_rename_edges`,
  `test_an_uncapped_list_is_left_exactly_as_collected`,
  `test_a_missing_collection_file_is_a_no_op_that_never_runs_git` and
  `test_a_failed_git_measurement_fails_the_step_instead_of_passing_scope` run the
  shipped script under node against a real git checkout (skipped when node is absent,
  like the publish-script tests beside them).

The same note, byte for byte, is committed on every branch that carries this change, so
landing more than one of them cannot count these tests twice.
