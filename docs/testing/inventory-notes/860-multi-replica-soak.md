---
inventory-delta:
  packages/maistro-core/tests: +1
  packages/maistro-server/tests: +1
  tests/: +32
---
# 860-multi-replica-soak

Adds multi-replica load, concurrency, and failover soak coverage for `#860`:

- `packages/maistro-core/tests` (+1): `test_ensure_schema_fences_ddl_behind_advisory_lock` in `packages/maistro-core/tests/persistence/test_pg_learnings.py` proving `PgLearningStore.ensure_schema()` serializes DDL behind `pg_advisory_xact_lock` (`_SCHEMA_LOCK_KEY = 0x6D61_656C`) for concurrent two-replica boots (F7).
- `packages/maistro-server/tests` (+1): `test_full_ceiling_answers_429_with_retry_after` in `packages/maistro-server/tests/api/test_tasks_concurrency_backpressure.py` proving `POST /tasks` returns `429` + `Retry-After` on full per-principal active root Run ceiling and recovers once a slot frees (F9).
- `tests/` (+32): `tests/test_soak_multi_replica.py` covering `scripts/soak-multi-replica.py` hard/soft promotion gates, live HTTP load/idempotency/rate-limit/failover probes, CLI subcommands, and Schema-1 `soak-evidence.json` round-trip validation against `scripts/promote_release.py` (plus F10 `http_503` exclusion assertion in `tests/test_prod_stack_boot_contract.py`).
