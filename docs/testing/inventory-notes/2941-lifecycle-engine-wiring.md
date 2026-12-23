---
inventory-delta:
  packages/maistro-core/tests: +61
---
# 2941-lifecycle-engine-wiring

Added 61 tests (0 removed) for issue #2941 ([SLICE][#22] Drive
reinforce/contradict/decay/consolidation/conflicts from Runs on durable
backends):

- `packages/maistro-core/tests/persistence/test_sqlite_learning_lifecycle_ops.py`
  (+26): the SQLite twin implements the `LearningLifecycleStore` surface —
  point read, reinforce/contradict (counters, confidence clamp, the
  `last_confirmed_at` decay anchor, NULL-confidence rows staying unmeasured,
  the anti-pattern epistemic floor), supersede (KeyError on out-of-scope,
  retire-before-store so dedup cannot fold the replacement into the row it
  replaces, lineage both ways, ADR-057 gated write), `apply_decay` (aged rows
  move, fresh/terminal/unmeasured do not), and `consolidate` (same-axes
  ≥0.5-overlap absorb, earliest survivor keeps merged evidence, org/tool
  scoping, gated write), plus restart-durability round trips.
- `packages/maistro-core/tests/persistence/test_pg_learning_lifecycle_ops.py`
  (+23): the same semantics pinned against a real migrated PostgreSQL (skips
  without `MAISTRO_TEST_PG_DSN`, like the other `test_pg_*.py` modules).
- `packages/maistro-core/tests/agents/test_lifecycle_wiring.py` (+12): the Run
  path (`Agent._persist_run`) drives the lifecycle — success reinforces,
  failure contradicts, decay and consolidation sweeps ride the Run, sweeps
  failing never fails the user turn, a plain (non-lifecycle) store keeps its
  exact prior behavior, the measured outcome ratio is the last word on
  confidence (a tie stays a tie after a reinforcing Run), and the same wiring
  is proven on the durable SQLite twin.
