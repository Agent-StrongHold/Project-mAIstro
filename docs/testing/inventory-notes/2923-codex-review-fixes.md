---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
  packages/maistro-core/tests: +9
---
# 2923-codex-review-fixes

Ten regression tests added with the fixes for the automated review of pull request
2923. Nothing was removed or moved between suites, so there is no compensating change
hidden in these numbers.

`packages/maistro-core/tests` gains nine:

- `tests/builders/test_hunk_approval.py`, six:
  `test_hunk_ending_in_blank_context_line_still_applies`,
  `test_trailing_spaces_in_the_last_patch_line_are_applied` and
  `test_split_stops_at_the_line_counts_in_the_hunk_header` cover splitting a diff
  into hunks without trimming whitespace the patch depends on;
  `test_a_diff_read_from_the_edited_directory_is_settled_not_replayed`,
  `test_settling_keeps_accepted_hunks_and_takes_rejected_ones_back_out` and
  `test_settling_refuses_and_changes_nothing_when_the_directory_moved_on` cover
  `finalize_worktree_diff`, which settles a diff whose changes are already in the
  working directory.
- `tests/builders/test_worktree_resume.py`, two:
  `test_salvaged_untracked_file_never_overwrites_one_the_resumed_revision_has` and
  `test_salvaged_directory_never_replaces_a_file_the_resumed_revision_has`.
- `tests/cli/test_builders.py`, one:
  `TestApplySettlesChangesAlreadyInTheDirectory::test_apply_keeps_the_edits_that_are_already_in_the_working_directory`.

`packages/hive-conductor/backend/tests` gains one, in
`test_workshop_stream_and_evidence.py`:
`test_stream_resends_the_snapshot_when_runs_change_while_connected`. The change to
stale-heartbeat detection is covered by a new case inside the existing
`test_attention_projects_repair_exhausted_and_stale_or_missing_heartbeats` in the same
file, which adds no test id.
