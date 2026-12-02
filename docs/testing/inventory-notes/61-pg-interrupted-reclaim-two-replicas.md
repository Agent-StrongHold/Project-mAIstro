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
