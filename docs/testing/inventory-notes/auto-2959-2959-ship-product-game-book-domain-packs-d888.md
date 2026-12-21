---
inventory-delta:
  packages/maistro-core/tests: +4
---
# auto-2959-2959-ship-product-game-book-domain-packs-d888

Four node IDs added to
`packages/maistro-core/tests/graph/durable_runs/test_fence_decisions.py`
(forty before, forty-four after) for slice #2959 (`domain-packs-hitl-fence`,
epic #789 M7-A5). Nothing was removed or moved between suites, so no
compensating change is hidden in this number. One existing test,
`test_rubric_redirect_mints_revision_against_same_goal_revision`, was extended
in place with assertions that Rubric revision 1 stays queryable and unchanged
after the redirect (the "old revision still queryable" half of the slice's
acceptance criterion) and does not change the count.

Why: until this change, "a redirect-goal decision mints a new Goal revision"
was only ever proven against a test-local Goal stand-in
(`_GoalAuthority`). The fence's `GoalRevisionRedirector` port promised that
canonical Goal persistence would implement it, `maistro.goals` has since
landed, and nothing bridged the two — `redirect_fence(` had no production
caller and no adapter over the real store. The new
`maistro.graph.durable_runs.goal_lineage.GoalStoreLineage` is that adapter:
it mints through `GoalStore.append_revision` (compare-and-set on the Run's
bound revision) and answers the Rubric store's synchronous liveness seam from
the same canonical chain.

- `test_redirect_goal_mints_a_revision_the_goal_catalog_lists` (memory and
  SQLite `GoalStore`) runs a loop to its fence, redirects `goal`, and then
  looks the revision up where a reviewer would — `list_goal_revisions` on the
  real store — asserting `[1, 2, 3, 4]`, revision 3 untouched, Goal identity
  unchanged, and the Rubric cascade re-bound onto revision 4.
- `test_redirect_goal_refused_when_the_run_names_a_stale_goal_revision` mints
  revision 4 out-of-band under a Run bound to 3 and pins that the fence
  refuses, writes no decision, mints no Rubric revision, and leaves the
  catalog as the other writer left it.
- `test_lineage_refuses_to_mint_outside_the_goals_scope` pins the workspace,
  project, and unknown-Goal refusals at the adapter, with the catalog
  unchanged.

Mutation check: with the adapter's `append_revision` replaced by a pointer
copy that persists nothing, the catalog test fails on both backends with
`assert [1, 2, 3] == [1, 2, 3, 4]` — the exact "the stand-in answers but the
canonical catalog never grows" regression it names.
