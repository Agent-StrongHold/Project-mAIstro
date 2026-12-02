---
inventory-delta:
  packages/maistro-core/tests: +2
---

# Issue #61: configured PostgreSQL interrupted-reclaim evidence

Adds two tests to the maistro-core suite:

- `runs/test_pg_recovery_disposition_events.py::test_pg_interrupted_reclaim_replays_through_two_configured_containers`
  commits the physical Attempt reclaim, closes the original Container and pool,
  and reopens two independently configured Containers/pools. A barrier lets both
  production selectors discover the same terminal Attempt before reconciliation.
  Only the ordinary `recover_abandoned_attempts` ticks perform healing. Assertions
  require PostgreSQL Run/Event stores (no memory fallback), parked Run/NodeRun,
  full Workspace/Project/Run/NodeRun/Attempt correlation, one canonical sequence,
  one compatibility-bus delivery and one durable trigger-log occurrence. Further
  sweeps/reloads must preserve that identity without another delivery.
- `events/test_recovery_sink_wiring.py::test_required_postgres_evidence_cannot_silently_skip`
  proves that this suite's
  PostgreSQL requirement fails closed when `MAISTRO_REQUIRE_PG_LEGS=1` but its
  database URL is absent, matching the adjacent PostgreSQL evidence suites.

The full-spine oracle uses `MAISTRO_TEST_PG_DSN` against the migrated database,
like its adjacent recovery tests; it is not an event-only-schema PG test.
The existing PostgreSQL restart test now closes its Container before releasing
its supplied pool. No production scheduler, event authority or lifecycle is
added. This is evidence for the terminal-Attempt-before-reconciliation window,
**not** proof of recovery from an event append failure *after* parent parking,
nor a census of all product progress families. Issue #61 remains open.

## CI repair: `durable-events` failed on an unmigrated pool

At `5b3f9ee7d983` the `durable-events` job failed with
`asyncpg.exceptions.UndefinedTableError: relation "canonical_event_log" does not exist`.
`events/test_recovery_sink_wiring.py::test_pg_swept_attempt_persists_identity_that_survives_store_restart`
opened a raw pool against `MAISTRO_TEST_DATABASE_URL` and handed it to
`create_container`. That job's service is a plain, unmigrated `postgres:17`, so
`PgEventStore.ensure_schema` (which is preflight-only and deliberately performs
no DDL) correctly refused the missing table. The test now uses the existing
`canonical_event_schema` fixture, which renders Alembic revisions 030 + 075 into
an isolated schema and points both the original and the "restarted process"
pool at `<schema>,public` — the same pattern as the sibling
`test_canonical_projection_pg.py`. No runtime DDL or production schema authority
is added, no test is removed, and the suite's node count is unchanged (19671).

Reproduced before the fix against an empty database:

```
$ MAISTRO_TEST_DATABASE_URL=... MAISTRO_REQUIRE_PG_LEGS=1 \
    uv run pytest packages/maistro-core/tests/events/test_recovery_sink_wiring.py -q
FAILED ...::test_pg_swept_attempt_persists_identity_that_survives_store_restart
asyncpg.exceptions.UndefinedTableError: relation "canonical_event_log" does not exist
1 failed, 6 passed
```

After the fix, with the same empty database and CI's arguments
(`MAISTRO_REQUIRE_PG_LEGS=1`, `REQUIRE_AUTH=false`, `MAISTRO_DRY_RUN=1`):

```
$ uv run pytest packages/maistro-core/tests/events -q
596 passed, 8 skipped
$ uv run pytest tests/migrations/test_event_schema_agreement.py -q
5 passed
```
