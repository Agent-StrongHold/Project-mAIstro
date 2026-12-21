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

Implementation revision: `40be041f703ad8b745736a413f425ff1f12a623a` (over
starting implementation `0f83c3960dad8e97cdf978a03ea3953a5ea04bdb`). The full
54-case matrix preceded formatting/import ordering and prose-only adjustments;
no behavior changed afterward. At that committed revision, re-executed:

```sh
uv run pytest \
  packages/maistro-core/tests/graph/durable_runs/test_hitl_settlement.py \
  packages/maistro-core/tests/graph/durable_runs/test_continuation_conformance.py \
  packages/maistro-core/tests/graph/durable_runs/test_hitl_paused_index.py \
  packages/maistro-core/tests/graph/durable_runs/test_fair_scan.py \
  packages/maistro-core/tests/graph/durable_runs/test_hitl_due_fairness.py \
  -x -q -k 'not 3200'
```

Result: **218 passed, 18 deselected, zero skips**. The 18 larger matrix cases
were exercised in the earlier complete run, not treated as skipped evidence.
Also passed: `uv run ruff check .`, `uv run ruff format --check .`,
`uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests`
(22,596 collected identities), `uv run python scripts/check-durable-table-inventory.py`
(143 tables), and `git diff --check`. Subsequent changes only record these results.

Excluded: browser/HTTP transport execution, database-server crash/restart,
continuous adversarial backlog mutation, and repeated restarts before a worker
can complete a bounded scan. A restart here means a cold worker's adapters and
connections over already persisted canonical data, not a database outage.
Canonical settlement and authorization owners are unchanged (ADR-083026-6c72
and ADR-082826-d9f5); no scheduler or authority is introduced.
