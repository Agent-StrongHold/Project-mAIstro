# Epic-20 slice D1 (`epic-20-d1-task-queue-scheduling`, issue #2932) — verification evidence

First-hand re-proof for the task-queue/scheduling slice: task-queue durability
and restart recovery (#91) and restart-safe, bounded, replica-safe recurring
schedules (#92 with #850/#1200 on M1 #1199's canonical tick). Role: verifier +
writer, lane `L20`/`L2932`.

The slice ledger this evidence was first written into (`docs/planning/epic-20-slices.md`,
PR #2794) was retired by PR #3092 in favour of native sub-issues; the slice
definition now lives in #2932 and the retired file remains readable at
`72cb96dd27^`. This document is the durable home for the re-proof. The driver
produced no `check-*.log` files for any attempt on this lane, so every result
below was executed locally on the lane worktree. No GitHub calls or mutations
were made.

## Heads verified

- Assigned head `560d5e3f72` (pre-merge, docs-only on top of `28e0b3ed4f`): its
  2026-12-11 re-proof is superseded by this round and is not relied on.
- Develop sync: `origin/develop` had moved 99 commits. Merge commit `b423797bee`
  brings in `eebe672ba4` and resolves the two conflicts (the retired ledger:
  deletion accepted, evidence relocated here; `ATTEMPT-RETRO.md`: develop's
  version kept — lane retros are job artifacts). Merge commit `307c166b11`
  brings in the develop tip `c0d6b2e9e6` with no conflicts;
  `git merge-base --is-ancestor c0d6b2e9e6 HEAD` exits 0.
- Reconciled head `307c166b11`: the whole battery below was executed on this
  tree. The migrated schema is alembic head `080` (the 2026-12-11 round ran
  against `076`; four durable migrations have landed since).

## Acceptance criteria → executed evidence

Database: a dedicated `pgvector/pgvector:pg18` container, migrated with
`uv run alembic upgrade head`, exported as `MAISTRO_TEST_PG_DSN`. Every
PostgreSQL-backed anchor below skips silently without that variable, so an
unmigrated run is not evidence; the scheduler anchors were additionally run
with `MAISTRO_REQUIRE_PG_LEGS=1`, which turns a skipped pg leg into a failure.

### 1. Cross-replica `GET /v1/tasks/{id}` converges on canonical Run truth (replica and restart paths)

- `uv run pytest packages/maistro-server/tests/test_task_restart_recovery.py
  packages/maistro-server/tests/test_task_cross_replica_visibility.py -q -rs`
  → **3 passed, 0 skipped**.
- Restart path: `test_queued_task_survives_sigkill_and_executes_exactly_once_after_restart`
  (`test_task_restart_recovery.py`) SIGKILLs the first instance between
  admission and dispatch, rehydrates through `queue.recover(run_store)` on the
  next boot, runs the task exactly once, and reconciles a byte-identical
  resubmission to the original admission through the durable idempotency claim
  store (#1176); a third stock instance proves recovery is idempotent against
  an already-recovered queue (`:316`).
- Replica path: `test_a_queued_task_is_visible_on_every_replica_and_failover_runs_it_exactly_once`
  (`test_task_cross_replica_visibility.py:352`) reads the task on the
  admitting replica and on a peer through `GET /v1/tasks/{task_id}` (`:397`,
  `:405`), SIGKILLs replica A while the task is still QUEUED, and pins that the
  surviving replica answers the winner's converged truth.
- Authorization half on the same durable path:
  `test_a_foreign_principal_cannot_read_a_task_through_the_durable_tier`
  (`:497`) — the owner's bearer reads on both replicas (`:543`, `:550`); a
  foreign bearer is refused with 404 (`:563`), so the durable lookup's
  principal filter, not the process cache, is what refuses.

### 2. Recurrence is canonical-due based, replica-safe, and bounded under load

- `uv run pytest test_scheduler_bounded_tick.py test_schedule_frequency_floor.py
  test_schedule_timezone_health.py test_schedule_canonical_definitions.py
  test_scheduler_canonical_due.py test_schedule_projection_authority.py -q -rs`
  (under `packages/hive-conductor/backend/tests/`) → **150 passed, 0 skipped**
  with `MAISTRO_REQUIRE_PG_LEGS=1`.
- Bounded catch-up (#1200): `test_a_walk_cut_short_by_its_budget_is_reported_and_reamined`
  (`test_scheduler_bounded_tick.py:139`),
  `test_a_window_the_host_clamps_is_reported_at_the_tick` (`:178`),
  `test_a_zero_window_is_honored_not_replaced_by_the_default` (`:211`), and
  `test_a_stale_backlog_tick_stays_within_bounded_wall_time` (`:247`) — a
  seven-day stale backlog ticks under a 2 s wall bound *and* the structural
  cap `runs_so_far <= 512` (`:274`), so the bound is not this machine's speed.
- Frequency floor/cap (#1200): create-time refusal of a per-minute schedule
  and of the measured list form, update-time refusal below the floor with a
  rename still allowed, cap and substrate-ceiling refusals, and
  `test_floor_and_cap_settings_outside_the_safe_bounds_fail_at_startup`
  (`test_schedule_frequency_floor.py:186`).
- Canonical definitions (#1199): canonical-row writes scoped to the root
  project, `test_backfill_puts_a_missing_row_once_and_never_rewinds_its_cursor`
  (`test_schedule_canonical_definitions.py:257`),
  `test_backfill_repairs_a_drifted_projection_without_touching_the_canonical_row`
  (`:297`), and `test_concurrent_updates_leave_both_rows_agreeing` (`:410`).
- Canonical due: the store fixture is parametrized `sqlite`/`postgres`
  (`test_scheduler_canonical_due.py:65`), so durable due state is proven on
  both SQL backends; `test_stale_due_snapshot_cannot_override_locked_edit`
  (`:267`, parametrized over delete/disable/future/future-cursor) and
  `test_restart_consumes_queued_run_without_refiring` (`:475`, with and
  without an existing run) pin the restart contract.
- Cross-store replica safety: `test_independent_processes_racing_startup_converge_on_canonical_truth`
  (`test_scheduler_projection_authority.py:719`, store fixture parametrized
  `memory`/`sqlite`/`pg` at `:182`) passed on the sqlite and pg legs. The
  memory leg skips by design — "two processes need durable state to share"
  (`:734`) — which is a store-capability statement, not a product gap.
- Supporting: `test_scheduler.py` + `test_manual_fire_canonical.py` +
  `test_scheduler_projection_authority.py` → **114 passed, 1 skipped** (the
  designed memory leg above; occurrence owed/resolved/cursor-claimed identity
  per #850).

### 3. Timezone/DST handling and projection authority across stores

- `test_scheduler_timezone_health.py` — 13 tests, all inside the 150 above
  (status reporting for never-started/running/crashed, start failure recorded
  and re-raised, timezone probe availability recorded by source, refusal when
  the zone database is missing).
- Projection authority held to the same tests across stores: the
  `memory`/`sqlite`/`pg` parametrized fixture above runs every projection
  authority test per store, and the pg legs were forced with
  `MAISTRO_REQUIRE_PG_LEGS=1`.
- DST arithmetic beyond the tz-health surface:
  `uv run pytest packages/maistro-core/tests/scheduling/test_cron.py
  packages/maistro-core/tests/scheduling/test_cron_interval.py -q` → **57 passed**,
  including `test_wall_time_is_stable_across_a_dst_transition`
  (`test_cron.py:178`) and the naive-wall-time gap search
  (`test_cron.py:327`).

### 4. Residual gaps → Slice 5 deferral log

None found in this round: no anchor failed, and the only skip is the designed
memory-leg skip named above. Nothing was appended to the Slice 5 deferral log
(#2936) because there is no residual to defer; the stale `#346`/`#347`
citations in `KNOWN-GAPS.md` belong to Slice 5 itself and were not touched
here.

## Gates at the reconciled head `307c166b11`

- `uv run ruff check .` → "All checks passed!".
- `uv run ruff format --check .` → 5081 files already formatted.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` (CI's exact arguments) →
  1256 reviewed identities → 1256 findings, exit 0; no ledger amendment.
- `uv run python scripts/check-doc-links.py`,
  `scripts/check-backlog-consistency.py`, `scripts/check-adr-index.py`,
  `scripts/check-retired-guidance.py`, `scripts/check-release-consistency.py`,
  `scripts/check-merge-markers.py`, `./scripts/verify-monorepo-layout.sh` and
  `uv run pytest tests/test_branch_policy.py tests/test_check_merge_markers.py`
  → all green (run after this file was added).
