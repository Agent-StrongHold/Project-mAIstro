---
inventory-delta:
  packages/hive-conductor/backend/tests: 0
  packages/maistro-core/tests: 0
  tests/: 0
---

# #1199 assigned-head real PostgreSQL revalidation

Exact candidate: `b50ba4c3b8e2e1c6abf256fee496b10f6cec6d6d` (implementation is unchanged; this commit records validation). No `check-*.log` files were present in the assigned job directory. Reviewed accepted ADR-082126-f69c (recurrence creates canonical Runs, no second runtime) and ADR-082426-82c7 (the occurrence claim, not the cursor, owns uniqueness); neither conflicts with the issue's canonical scheduler/store authority.

## Fresh execution

Started a local `pgvector/pgvector:pg18` service and applied the repository migration chain through revision 069 using `DATABASE_URL=postgresql+asyncpg://... uv run alembic upgrade head`.

- A first targeted pytest invocation used the SQLAlchemy `postgresql+asyncpg://` URL for `MAISTRO_TEST_PG_DSN`, which the psycopg fixture rejects (`missing "="`); corrected to psycopg's `postgresql://` DSN before counting evidence.
- `MAISTRO_TEST_PG_DSN=postgresql://... uv run pytest packages/hive-conductor/backend/tests/test_scheduler_canonical_due.py packages/hive-conductor/backend/tests/test_scheduler_projection_authority.py packages/hive-conductor/backend/tests/test_schedule_canonical_definitions.py packages/hive-conductor/backend/tests/test_schedule_projection_authority.py packages/maistro-core/tests/scheduling/test_store.py packages/maistro-core/tests/scheduling/test_admission_backend_parity.py -x -q` — **266 passed, 1 skipped**; the Postgres parameterized legs executed against the migrated pg18 database.
- `MAISTRO_TEST_PG_DSN=postgresql://... uv run pytest packages/maistro-core/tests/scheduling -x -q` — **327 passed**; includes the SQLite cursor serialization and schedule-occurrence claim/store coverage.
- `MAISTRO_TEST_DATABASE_URL=postgresql+asyncpg://... MAISTRO_TEST_PG_DSN=postgresql://... MAISTRO_PARITY_MODE=m1-closeout MAISTRO_PARITY_STRICT=1 uv run pytest tests/cross_product_parity/test_cross_product_parity.py -k 'schedule_required or schedule_fire or scaffold_only' -x -q -s` — **3 passed, 23 deselected**. Emitted `M1_PARITY_EVIDENCE {"executed": true, "scenario": "scheduler-occurrence-to-conductor", "status": "PASSED"}`.
- `uv run ruff check .`, `uv run ruff format --check .`, and `uv run python scripts/check-suite-inventory.py` — passed; 3644 files formatted, 21 suites match inventory.
- CI-exact vulture baseline command — passed; 1221 reviewed identities equal 1221 findings, no ledger amendment warranted.

## Acceptance accounting

- Production due authority: `services/scheduler.py::_tick_due` enumerates `container.schedule_store.due(now=now)` and re-reads canonical state under `definition_lock` before evaluation.
- No-fire future cursor and far-future selection: `test_no_fire_persists_next_due_and_stops_selection` passed in the real-Postgres canonical-due selection.
- Tick/manual interleaving and restart: `test_tick_and_manual_fire_share_definition_lock_and_keep_both_counts` and `test_restart_consumes_queued_run_without_refiring` passed in that selection.
- Canonical/projection persistence and stale-row restart behavior: projection-authority and canonical-definition suites passed against real pg18.
- Serialized cursor semantics and uniqueness: core scheduling and admission backend parity tests passed; ADR-082426-82c7 requires occurrence identity to remain the uniqueness authority.
- Strict scheduler-to-Conductor closeout: executed and passed as above.

The separate issue closure clause requiring **negative-before/positive-after CI evidence on the integrated branch** remains UNVERIFIED: this worktree cannot trigger post-integration CI, and no verifier logs were supplied. No test functions were added or removed; inventory delta is zero. This is local acceptance evidence, not integration approval.
