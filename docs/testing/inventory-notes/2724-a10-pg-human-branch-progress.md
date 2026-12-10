---
inventory-delta:
  packages/maistro-core/tests: +0
---
# #2724 — independent progress beside an external-human pause on PostgreSQL

Adds two parameterized nodes in
`packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py`,
reusing the fixture and shared probe in `test_pg_external_settlement_replicas.py`.
Expected failures live separately because the existing certification regression
requires every test definition in the original PG suite to remain citable.
That gate initially rejected the mixed placement; no gate or assertion was
weakened to resolve it. The positive-suite test definitions remain unchanged.
The existing sibling-retry case parks a system-owned external-result wait;
these cases instead park a human NodeRun and derive the typed external-human
interaction on an independently pooled peer. The single-hop control proves a
completed sibling is visible in canonical PostgreSQL rows and survives
settlement/recovery without replaying its NodeRun or Attempt.

**Repair round 2026-12-10 (this note's delta is unchanged at +0; the node
count never moved — the strict `xfail` on the three-hop parameter did):** the
executor now lets ready routed successors execute while a human pause parks
(#2724 AC1). `_paused_frontier_state` gains `progress_ready`: routed
successors join `active_node_ids` beside the parked member, the run stays
`RUNNING`, and nothing is written to `deferred_frontier`; the fold that
exhausts the ready work re-parks on the persisted pause entries through
`_reparked_frontier_state` (parked members back on the frontier, run
`PAUSED`/`WAITING`, wakeup derived from the entries). The walk dispatches only
`_executable_frontier` members — parked members stay parked until a
settlement verb re-queues them or their own timer-resumable pause elapses,
judged by the tick clock the resume walked in with (`now` threaded from
`resume_durable_graph` through `_walk`). Advancement folds no longer pop the
`pause`/`pauses` metadata while live parked members remain, and
`_partition_ready_targets` treats live pauses as roots so a fan-in waiting on
the parked branch never reads as ready mid-extension. The failure fold keeps
#2721 AC3's deferral unchanged: retries and their routed successors still
defer behind a parked interaction. The three-hop parameter lost its strict
`xfail` and passes on real PostgreSQL (fresh DB at alembic `077`, both
parameters green in one run with the full settlement-replicas suite, 14
passed); the post-settlement control still proves the branch is valid and
completes exactly once without replaying the sibling.

This is **library-seam evidence only**: authorization is fixture-supplied,
and no external HTTP, deployed invitation, OIDC or policy-bound signature is
exercised. It does not move `independent_branch_progress` into the HTTP pack's
covered vectors or authorize a certification claim. The required PG flag must
be set for certification validation; a skipped test is not evidence. No
production code, quality ledger or grant changes.

Sensitivity control: an out-of-tree pytest plugin that forces the production
executor's `_edge_parallel` to return false makes the single-hop node fail at
its completed-sibling assertion (zero sibling rows), not at setup. The plugin
is not installed in the normal run and makes no tree edits. `--runxfail` no
longer exposes a requirement failure in this file: both parameters are
executable requirements, and a regression in the progressing-park fold fails
the three-hop node at its `missing`-successors guard.
