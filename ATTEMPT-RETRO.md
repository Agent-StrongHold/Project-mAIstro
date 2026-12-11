# ATTEMPT RETRO — lane L20 (epic #20, Slice D1: task-queue-scheduling re-proof)

## What I tried
- Frozen scope: Slice D1 only (`epic-20-d1-task-queue-scheduling`, P0) of the merged slice plan (PR #2794, head 28e0b3ed4f). No KNOWN-GAPS/#346/#347 work (that is Slice 5/D5's).
- Started dedicated Postgres for this worktree: `docker run --name auto-20-d1-pg -p 127.0.0.1:15945:5432 pgvector/pgvector:pg18`, then `DATABASE_URL=... uv run alembic upgrade head` (migrations 001→076 applied).
- Ran the #91 anchors with `MAISTRO_TEST_PG_DSN`: `pytest packages/maistro-server/tests/test_task_restart_recovery.py packages/maistro-server/tests/test_task_cross_replica_visibility.py -q` → **3 passed** (first run without DSN: 3 skipped — an unmigrated run is not evidence).
- Ran the 6 #92/#850/#1200 anchors: `pytest packages/hive-conductor/backend/tests/test_scheduler_bounded_tick.py test_schedule_frequency_floor.py test_scheduler_timezone_health.py test_schedule_canonical_definitions.py test_scheduler_canonical_due.py test_schedule_projection_authority.py -q` → **150 passed** (34 PG-leg skips without DSN, 0 with).
- Supporting runs: `test_scheduler.py` + `test_manual_fire_canonical.py` + `test_scheduler_projection_authority.py` → **114 passed, 1 designed skip**; `packages/maistro-core/tests/scheduling/test_cron.py` + `test_cron_interval.py` → **52 passed** (dedicated DST section).
- Confirmed coverage claims by reading the tests, not just run counts: cross-replica GET/SIGKILL failover/exactly-once claim race (cross_replica docstring §1–4); bounded tick asserts the 512-occurrence walk cap structurally plus a generous wall bound; projection authority is parametrized memory/sqlite/pg; canonical-due is parametrized sqlite/postgres; DST math lives in core `test_cron.py` (naive-wall-time search), tz *health* in the named anchor.
- Updated `docs/planning/epic-20-slices.md`: Slice 1 ACs checked with a dated re-proof evidence block. No tests added → no inventory-notes delta. `ruff check` + `ruff format --check` clean.

## What worked
- Dedicated pg18 container on port 15945 avoided touching the shared `maistro-postgres` (5433) and another lane's `auto-22-slice4-pg` (15944).
- All 319 test executions passed; the only skip is by design (memory leg of the two-process convergence test cannot share memory state — sqlite+postgres legs passed).
- Zero product-code changes needed: the anchors genuinely pin the claimed behavior on this tree.

## What didn't
- `uv run python scripts/check-suite-inventory.py` locally ends with "One or more suites failed to collect. That is a broken suite, not inventory drift" — the pre-existing ~34 local collection errors without services up (AGENTS.md); not caused by this lane (docs-only diff). CI runs it with services up.
- No `check-*.log` verifier files exist in the job directory (consistent with all three prior retros); ran the battery directly.

## What might work next
- Lanes D2 (canvas/design-studio), D3 (conductor stability), D4 (identity) run the same re-proof pattern with their own anchors; D5 then consolidates the deferral log and repairs the stale `#346`/`#347` cites in `KNOWN-GAPS.md:293-306`.
- Slice 5 should also re-check `KNOWN-GAPS.md` release-notes truth for #96/#440.
- For PG-backed anchors, export `MAISTRO_TEST_PG_DSN` first; an unmigrated/no-DSN run silently skips and can masquerade as green.
