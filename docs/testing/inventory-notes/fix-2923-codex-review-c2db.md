---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
  packages/maistro-core/tests: +7
---
# fix-2923-codex-review-c2db

Eight regression tests added with the fixes for the second round of automated review on
pull request 2923. Nothing was removed or moved between suites, so there is no
compensating change hidden in these numbers. The frontend reducer tests (six, in
`packages/hive-conductor/frontend/tests/workshopStream.test.ts`) run under `node --test`
and are not part of this Python inventory.

`packages/maistro-core/tests` gains seven:

- `tests/builders/test_builders_harness_seams.py`, three:
  `test_a_failed_salvage_keeps_the_worktree_and_says_where_it_is`,
  `test_a_failed_salvage_on_a_clean_exit_also_keeps_the_worktree` and
  `test_a_successful_salvage_still_removes_the_worktree` pin that a worktree is only
  removed after its quarantine salvage succeeded.
- `tests/builders/test_model_pack_schema.py`, four:
  `test_a_verified_pack_with_an_explicit_allowlist_loses_every_other_tool`,
  `test_an_empty_allowlist_allows_no_tool_and_no_allowlist_restricts_nothing`,
  `test_an_allowlist_only_narrows_an_inferred_pack_never_widens_it` and
  `test_the_dispatch_gate_names_the_allowlist_when_it_refuses_a_tool` pin that a pack's
  explicit `tools_allow` reaches dispatch and only ever narrows what trust and autonomy
  already permit.

`packages/hive-conductor/backend/tests` gains one:
`tests/test_workshop_stream_and_evidence.py::test_a_pending_stacked_run_decision_reaches_the_stream_as_a_gate`
pins that an Attention item with the canonical stacked-run source kind becomes a
`gate.queued` stream event and is counted.
