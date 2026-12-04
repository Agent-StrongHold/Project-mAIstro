---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
  packages/maistro-core/tests: +1
---

# 2553-diff-coverage-branch-repair

Repair of the exact diff-coverage branch failures CI recorded at head
0286b46fe (job 144836346116): the per-file branch-arc floor (80%) failed on
two files of the #2553 Project-tabs change. No behavior changed.

**hive-conductor/backend +1** —
`test_an_unexpected_store_failure_is_a_controlled_500`: a store failure from
outside the canonical refusal vocabulary renders as `project_refusal`'s
generic 500 ("Project store request failed") with no leak of the underlying
error in the response body. This pins the contract that made the collapsed
conditional redundant: `_serve` used to carry an `if refusal.status >= 500`
whose two arms were byte-identical raises; the arm split existed only to be
uncovered, so the repair is removing the dead conditional, and this test
gives the surviving single raise its own behavioral pin (the 500 path itself,
not just the 404/409 refusals that already exercised it).

**maistro-core/tests +1** —
`test_pg_rename_refuses_when_the_row_vanishes_before_the_lock` (PostgreSQL
leg only): the committed-concurrent-delete race that
`PgProjectScopeStore.rename_project`'s lock-and-reread exists for. CI's
recorded failure was the `if current is None` arc after the `FOR UPDATE`
re-read: 3 of 4 changed branch arcs taken. The test forces the interleaving
deterministically — authorization succeeds on the pre-transaction read, then
the row is deleted before the rename takes its lock — and asserts the rename
refuses with `ProjectNotFound` and leaves no resurrected row behind. Skips
without `MAISTRO_TEST_PG_DSN`; fails under `MAISTRO_REQUIRE_PG_LEGS`, so the
coverage-postgres producer cannot silently lose the leg.
