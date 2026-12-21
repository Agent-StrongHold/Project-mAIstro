---
inventory-delta:
  packages/maistro-core/tests: +54
---
# #3123: fair HITL deadline discovery

Salvages the prior attempt's tests and strengthens them to 54 collected cases.
Scope, Run and continuation owners all use the selected backend: memory,
SQLite or PostgreSQL. The matrix covers 32 and 3,200 earlier foreign or denied
rows, tied rejection deadlines, limit one, cold adapters over reopened SQLite
connections / independent PostgreSQL pools, and two independently connected
expiry workers. Discovery also validates delegation without consuming evidence.

`expire_hitl_pauses` is the exercised production entrypoint, called by
`packages/hive-conductor/backend/routes/hitl.py:949`. Per-tick index reads are
bounded by `DEFAULT_MAX_INSPECTED`; total reads and settlement ticks are asserted
against the stable backlog. Rejected Runs remain PAUSED. The missing-canonical
row regression injects a failed assembly after an indexed read: it failed with
`assert [] == [eligible_id]` before preserving that row's cursor position.

Executed with `MAISTRO_TEST_PG_DSN` pointing at a dedicated PostgreSQL 18
pgvector database migrated through Alembic 080:

- `uv run pytest packages/maistro-core/tests/graph/durable_runs/test_hitl_due_fairness.py -x -q`
  — **54 passed, no skips**, 1355.69 seconds.
- Initial salvaged tests: 24 passed on all continuation backends before the
  persistent-owner expansion; the earlier DSN-less run's eight skips are not
  acceptance evidence.

Excluded: browser/HTTP transport execution, database-server crash/restart,
continuous adversarial backlog mutation, and repeated restarts before a worker
can complete a bounded scan. A restart here means a cold worker's adapters and
connections over already persisted canonical data, not a database outage.
Canonical settlement and authorization owners are unchanged (ADR-083026-6c72
and ADR-082826-d9f5); no scheduler or authority is introduced.
