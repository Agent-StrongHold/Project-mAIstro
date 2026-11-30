---
inventory-delta:
  packages/hive-conductor/backend/tests: 0
  packages/maistro-core/tests: 0
  tests/: 0
---

# #1199 exact-head repair-round validation

Candidate before this note: `f095b6ee4940b15da5f145c73ca6256ebb0dbb8d`. No `check-*.log` files were present in the assigned job directory; the supplied prior result reported `NEEDS-DEEP-REVIEW` because integrated-branch negative-before/positive-after CI evidence was unavailable. Reviewed accepted ADR-082126-f69c (recurrence creates canonical Runs) and ADR-082426-82c7 (Run occurrence claim owns uniqueness); neither authorizes a second scheduler/execution authority.

## Evidence and focused test-fixture repair

Fresh real-PG checks initially exposed a non-hermetic PostgreSQL setup in `maistro-core/tests/scheduling`: its execution-spine fixtures created Projects for Workspace IDs without provisioning the canonical Workspace required by the production FK. This caused `ForeignKeyViolationError` before schedule behavior ran. Updated the relevant admission-parity fixture to provision/recover its deterministic Workspace and root, and the two occurrence-claim race scenarios to create their unique Workspaces before Projects. Test node IDs are unchanged (inventory delta zero).

- `MAISTRO_TEST_PG_DSN=postgresql://... uv run pytest packages/hive-conductor/backend/tests/test_scheduler_canonical_due.py packages/hive-conductor/backend/tests/test_scheduler_projection_authority.py packages/hive-conductor/backend/tests/test_schedule_canonical_definitions.py packages/hive-conductor/backend/tests/test_schedule_projection_authority.py packages/maistro-core/tests/scheduling/test_store.py -x -q` — **254 passed, 1 skipped**. The skip is the documented memory-only two-process case; durable SQLite and PostgreSQL legs ran.
- `MAISTRO_TEST_PG_DSN=postgresql://... uv run pytest packages/maistro-core/tests/scheduling/test_admission_backend_parity.py -x -q` after fixture repair — **12 passed**, including PostgreSQL.
- `MAISTRO_TEST_PG_DSN=postgresql://... uv run pytest packages/maistro-core/tests/scheduling -x -q` after repairing both real-PG workspace fixtures — **327 passed**.
- `MAISTRO_TEST_DATABASE_URL=postgresql+asyncpg://... MAISTRO_TEST_PG_DSN=postgresql://... MAISTRO_PARITY_MODE=m1-closeout MAISTRO_PARITY_STRICT=1 uv run pytest tests/cross_product_parity/test_cross_product_parity.py -k 'schedule_required or schedule_fire or scaffold_only' -x -q -s` — **3 passed, 23 deselected**; emitted `M1_PARITY_EVIDENCE {"executed": true, "scenario": "scheduler-occurrence-to-conductor", "status": "PASSED"}`.
- `uv run ruff check .`, `uv run ruff format --check .`, and `uv run python scripts/check-suite-inventory.py` — passed; 21 suites match, no inventory count change.
- CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` — passed; 1221 findings match 1221 reviewed identities, no ledger change.

A first combined invocation including `test_admission_backend_parity.py` failed at its PostgreSQL fixture with the missing-workspace FK above (256 passed, 1 skipped before the error); the complete core scheduling suite then exposed the same fixture omission in `test_pg_admission.py` (220 passed before failure). Both setup defects were repaired and the complete suite passed. No production behavior failure was observed.

## Acceptance accounting

- Canonical due selection, persisted no-fire future cursor, far-future exclusion, stale snapshot locking, tick/manual interleaving, restart, and canonical Run/NodeRun/Attempt execution: focused Hive canonical-due/projection suites passed against real PostgreSQL; strict scheduler-to-Conductor scenario emitted executed/PASSED.
- Startup migration, projection authority, edit/delete crash windows, tombstone behavior, and durable restart: canonical-definition and projection-authority suites passed against real PostgreSQL.
- SQLite serialized cursor and PostgreSQL row-lock parity, plus at-most-one Run per `(schedule_id, scheduled_for)`: core schedule store, full scheduling suite, and admission parity passed; ADR-082426-82c7 remains the uniqueness authority.
- Integrated-branch negative-before/positive-after CI gate and exact post-integration CI evidence: **UNVERIFIED**; this local worktree cannot trigger integration CI. No remote CI evidence was claimed.
