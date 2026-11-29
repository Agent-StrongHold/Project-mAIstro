---
inventory-delta:
  packages/maistro-core/tests: +1
---
# dot-schema-authority-1135-f504

Develop sync `c07d15f31f` into `dot/schema-authority-1135` (issue #1871,
Alembic as the canonical Event schema authority), the follow-up watermark
reconciliation commit, and the second sync to origin/develop `4cbbf425fa`
(fleet surface caps + persona swap; touches no `packages/maistro-core/tests`
case, so the delta below is unchanged).

What moved, relative to the baseline expectation (19502):

- The develop syncs' test restructuring nets **-3** collected cases in
  `packages/maistro-core/tests`: the #2506-era rework consolidated
  parametrizations inside the event suites (`test_pg_event_envelope.py` kept
  the same test functions with different case counts, `test_wiring.py` and
  `test_container_pg_durable_events.py` took both sides' additions while the
  branch's schema-authority variants replaced two develop-named legs). All
  suites collect cleanly: the merged tree collects 19,500 cases in this
  package with zero collection errors (verified via
  `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 uv run pytest
  packages/maistro-core/tests --collect-only -q`).
- The earlier repair added **+1** back:
  `test_pg_event_schema_authority.py::test_preflight_requires_only_insert_privileges_used_by_append`
  gains the `no_watermark_grant` leg, proving readiness refuses a pool with
  full `canonical_event_log` DML but no grant on the new
  `canonical_event_stream_watermarks` (migration 075) — readiness must fail
  before the first append dies mid-transaction, not after.
- The coverage-gate repair (this round) adds **+3**, the PostgreSQL legs of
  the `PgEventStore.purge_expired` contract in
  `tests/events/test_envelope.py`, whose absence left four changed lines of
  `events/pg_envelope.py` at 89.5% of 38 — below the diff-coverage floor
  (run 46201166995, job 141158374583): `test_a_postgres_purge_rejects_a_nonpositive_limit`
  (the `limit <= 0` guard), `test_a_postgres_purge_honors_legal_hold_workspaces`
  (the `workspace_id <> ALL($2::text[])` hold predicate, the hold-list
  parameter binding and the `$3` limit marker), and
  `test_a_postgres_purge_throttles_the_stored_volume_probe` (the probe-throttle
  early return before a second same-interval table scan). All three run only
  against a real PostgreSQL server (the `pg_pool` fixture), so the
  coverage-postgres producer measures them exactly where the previously
  uncovered lines execute; the count-sensitive legs clear the shared
  `canonical_event_log` first, mirroring the stored-volume probe test.

Net: -3 + 1 + 3 = **+1** against baseline 19502. No test moved to another
suite; the duplicate-evidence report stays at zero.
