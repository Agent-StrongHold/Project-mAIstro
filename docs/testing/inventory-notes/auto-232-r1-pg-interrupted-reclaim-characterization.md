---
inventory-delta:
  packages/maistro-core/tests: +2
---

# auto-232 — R1: interrupted-reclaim characterization on real PostgreSQL (#232)

Extends the two #1863/#232-P5a characterization nodes in
`packages/maistro-core/tests/runs/test_interrupted_reclaim_characterization.py`
with a `postgres` parametrization leg each (+2 collected node IDs), per the
#232 dispatch scope's single READY item (R1): adapt #1872's
`test_recovery_tick_rediscovers_reclaim_committed_before_reconcile` and
`test_explicit_recovered_reconcile_parks_same_reclaimed_evidence` to the real
`PgRunStore` with independent committed reads and fresh pools.

What the new legs prove, without touching the desired assertions (no
xfail/skip/inversion; the only skip is the tree's standard
"MAISTRO_TEST_PG_DSN is not set" environmental gate):

- The "walker" runs on an asyncpg pool the test built itself; the reclaim commit
  is injected exactly as on memory/SQLite (crash after physical CANCELLED+
  RECOVERED commit, before logical reconciliation).
- The walker's pool is closed before anything recovery-side reads — process
  death, not a copied object. The fresh owner reconciles on a second,
  independently built pool, so every pre-tick and post-tick assertion is an
  independent committed read; the pre-tick read observes the committed reclaim
  while no walker connection exists.
- Recovery then parks Run and NodeRun WAITING through the shipped public tick /
  explicit `CancellationCause.RECOVERED` reconcile, identical to the memory and
  SQLite legs, and the repeat tick is a fixed point (snapshot equality).

Unrelated Container services stay memory-backed in both replicas, the same
shape `test_pg_spine_crash_windows.py` ships; every lifecycle read/write goes
through the production `PgRunStore`.

Evidence (lane validation, pgvector/pgvector:pg18, migrated to alembic head):

- `uv run pytest packages/maistro-core/tests/runs/test_interrupted_reclaim_characterization.py -q`
  (no DSN): 4 passed, 2 skipped (PG legs skip; memory/SQLite unchanged).
- With `MAISTRO_TEST_PG_DSN` set: **6 passed, 0 skipped** — both named nodes
  pass on all three backends, so the P5a production repair holds on the
  canonical durability target at this SHA.

R1 boundary honored: fixture/test-boundary change only — no production change,
no subprocess harness, no xfail/skip/inversion.
