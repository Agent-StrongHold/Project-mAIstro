---
inventory-delta:
  packages/hive-conductor/backend/tests: 0
  packages/maistro-core/tests: 0
  tests/: 0
---

# #1199 independent verifier round at the assigned head

Exact candidate: `02b9b1960add4eb70a7534a359ed3b69a1c77158` (implementation
unchanged; this round re-executes the validation battery from scratch and
records the evidence). The prior chain's recorded validation failure was the
driver running `pytest packages/maistro-core/tests/conftest.py` (exit 5, "no
tests ran"): a conftest file has no test functions, so exit 5 is the expected
outcome of that command, not a scheduler defect. No production or test change
was warranted by any evidence this round.

## Fresh execution (lane-owned pg18 at 127.0.0.1:18999, migration chain at 069)

- `uv run ruff check .` — All checks passed.
- `uv run ruff format --check .` — 3644 files already formatted.
- `MAISTRO_TEST_PG_DSN=postgresql://...@127.0.0.1:18999/maistro uv run pytest
  packages/maistro-core/tests/scheduling -q` — **327 passed** (memory, SQLite,
  and PostgreSQL legs, including the concurrent-claim and cursor
  serialization races).
- `MAISTRO_TEST_PG_DSN=... uv run pytest
  packages/hive-conductor/backend/tests/test_scheduler_canonical_due.py
  packages/hive-conductor/backend/tests/test_scheduler_projection_authority.py
  packages/hive-conductor/backend/tests/test_schedule_canonical_definitions.py
  packages/hive-conductor/backend/tests/test_schedule_projection_authority.py
  packages/maistro-core/tests/scheduling/test_store.py
  packages/maistro-core/tests/scheduling/test_admission_backend_parity.py -q`
  — **266 passed, 1 skipped**; the skip is the documented memory-only
  two-process case (`test_independent_processes_racing_startup_converge_on_canonical_truth[memory]`),
  whose durable legs ran.
- `... pytest
  packages/hive-conductor/backend/tests/test_scheduler_projection_authority.py::test_a_deleted_schedule_is_not_resurrected_and_its_stale_row_is_removed -v`
  — memory/sqlite/**postgres** parametrizations all PASSED, confirming the
  projection-authority suite genuinely exercises the migrated pg18 schema.
- `MAISTRO_TEST_DATABASE_URL=postgresql+asyncpg://... MAISTRO_TEST_PG_DSN=...
  MAISTRO_PARITY_MODE=m1-closeout MAISTRO_PARITY_STRICT=1 uv run pytest
  tests/cross_product_parity/test_cross_product_parity.py -k 'schedule_required
  or schedule_fire or scaffold_only' -q -s` — **3 passed, 23 deselected**;
  emitted `M1_PARITY_EVIDENCE {"executed": true, "scenario":
  "scheduler-occurrence-to-conductor", "status": "PASSED"}` (strict #459
  closeout: real scheduler tick → canonical Run/NodeRun/Attempt → Conductor).
- `uv run python scripts/check-suite-inventory.py` — 21 suites match.
- CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` — 1221 reviewed identities
  equal 1221 findings; no ledger amendment warranted.
- `uv run python scripts/check-durable-table-inventory.py` — 125 durable
  tables each with declared retention.
- `uv run python scripts/check-backlog-consistency.py` — OK (KNOWN-GAPS.md
  entries for #1199/#2467 resolve).
- Full documented mypy command (`uv run mypy` over all seven `packages/*/src`
  trees) — Success, no issues in 961 source files (the transient
  `maistro_bootstrap.cli` import error was the missing `--extra bootstrap`,
  not this branch: `cli/_install.py` is untouched by the branch diff).

## Acceptance accounting

- Tick enumerates canonical due state: `services/scheduler.py::_tick_due`
  reads `container.schedule_store.due(now=now)`; the `stores.schedules`
  fallback executes only in the no-Container standalone composition.
  `test_scheduler_canonical_due.py` passed.
- Due-cursor persistence without a fire and far-future de-selection:
  `test_record_fire_without_a_fired_at_moves_only_the_due_cursor` (all three
  backends) and `test_no_fire_persists_next_due_and_stops_selection` passed.
- SQLite `record_fire` serialization / PG row-lock parity:
  `test_serialized_fire_count_disables_after_concurrent_admissions`,
  `test_concurrent_record_fire_on_one_store_does_not_lose_an_increment`,
  `test_concurrent_put_and_record_fire_on_one_sqlite_connection`,
  `test_concurrent_record_fire_does_not_lose_an_increment` (PG) passed.
- Multi-replica occurrence uniqueness (#850/#220 authority):
  `test_two_admitters_concurrently_claim_each_due_occurrence_once` passed.
- Restart from durable canonical state: `test_sqlite_schedules_survive_a_reconnect`,
  `test_restart_consumes_queued_run_without_refiring`, and the
  projection-authority restart tests passed on all backends.
- #2467 behavioral acceptance: canonical edit survives the kill-before-
  projection restart, deleted schedules are not resurrected, legacy rows
  migrate exactly once, tombstoned rows cannot override, create orphans and
  concurrent startups preserve one identity — the projection-authority and
  canonical-definition suites passed, with `test_the_retired_any_drift_push_reverts_an_acknowledged_edit`
  as the permanent negative-before leg (replays the retired policy, asserts
  it reverts the edit, then asserts the shipped policy preserves it).
- Strict #459 closeout executed and PASSED as above.

The only item this lane cannot produce is the post-integration CI run itself:
no GitHub mutations are permitted from this worktree, and the integrated
branch's CI evidence belongs to the merge process. The negative/positive
regression pair ships in the CI-reachable suite, so the gate evidence
executes on integration. No test functions were added or removed; inventory
delta is zero. This is local acceptance evidence at the exact candidate SHA,
not integration approval.
