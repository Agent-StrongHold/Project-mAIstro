---
inventory-delta:
---

# 1064-recert-verification

Recertification (Wave 1 RECERT, per the 2026-11-30 issue #1064 certification
directive) of the Evolve battle/finalize replay-safety contract at exact head
`6694ac46312a40462be039cb8931e186f167e96d` (branch `auto-1064-recert-1064`,
identical to the develop base dispatched for this lane; a descendant of the
required `develop@f4579ae07bbf`). Adds no tests and changes no code: this
round re-executed the acceptance evidence fresh, against a real migrated
PostgreSQL server (`pgvector/pgvector:pg18`, migrations `0001..075` applied
via `uv run alembic upgrade head`, including migration `070_evolve_domain_
publications`), not fixtures.

## What this head ships (verified by reading the tree, not by assumption)

- `services/evolve_domain_store.py` — versioned domain snapshot + ordered
  publication journal (`evolve_domain_snapshots` /
  `evolve_domain_publications`), with `PgEvolveDomainStore`
  (`INSERT ... ON CONFLICT DO NOTHING` exactly-once fence), a sqlite twin,
  and an honest in-memory twin (`backend == "memory"`).
- `maistro_evolve/tournament.py::record_battle` — optional
  `node_run_id`/`attempt_id` idempotency key: a recovered Attempt for the
  same logical NodeRun+benchmark returns the already-published battle
  without re-applying wins/losses/Elo; a caller without a NodeRun records
  fresh.
- `services/evolution.py::restore_or_initialize_domain_state` +
  `_replay_domain_journal` — a restarted process rebuilds the exact
  population/tournament from the newest snapshot plus journal replay
  (evaluation receipts, then battles, then finalize markers), and a broken
  store fail-closes execution instead of silently fabricating a population.
- `services/evolution_graph.py::_recovery_resolver` — reconstructs the node
  resolver purely from durable Run facts (frozen membership/battle capacity
  provenance, default config/harness, restored domain); exact-membership
  matching (missing AND extra members refused); committed-finalize drift
  exemption keyed to this Run's durable marker; raises
  `EvolveRecoveryBlocked` / `FinalizeReconciliationRequired` otherwise.
  `recover_stranded_evolution_runs` / `wake_due_evolution_runs` wired to the
  canonical recovery seam with a `ScanContinuation`.
- `services/evolution_recovery.py` — the 10 s recovery cadence, started in
  `services/evolution.py::start_evolution` (which also attaches the
  deployment-honest durable store via `select_domain_store()` and restores
  domain state before any cycle runs) and stopped in `stop_evolution`.
- `alembic/versions/070_evolve_domain_publications.py` — the shipped PG
  migration; `quality/durable-table-retention.json` carries both tables;
  `quality/vulture-baseline.json` authorizes `record_cycle_marker` /
  `get_cycle_marker`.

## Freshly executed evidence at this exact head

Environment: `MAISTRO_TEST_PG_DSN=postgresql://…@127.0.0.1:5433/maistro_recert1064`
(dedicated database in the existing pg18 container; `uv run alembic upgrade
head` to `075` first).

1. `uv run pytest packages/hive-conductor/backend/tests/test_evolution_restart_replay_pg.py -v`
   → **3 passed**, including
   `test_pg_distinct_os_process_recovers_killed_run`: leg 1 records the
   uninterrupted reference over PG; leg 2 kills the process after exactly
   two battle journal commits (`_KillingDomainStore`, `_ProcessKilled`)
   before the Attempt terminalizes; leg 3 runs the shipped recovery seam
   (`resume_due_graph_runs` + `_recovery_resolver` + `_admitted_by_evolve`)
   in a **child OS process** (`subprocess.run`, asserts different pid) and
   asserts `ids == reference_ids`, `population == reference_export`,
   `signature == reference_signature` (byte/semantic identity of
   population, tournament and lineage), `battles == 2`, status COMPLETED.
   This is the fault-injection + distinct-process + fresh-connection proof
   the close-only contract names.
2. Full restart/recovery matrix with PG legs enabled →
   `test_evolution_restart_replay.py` + `test_evolution_recovery.py` +
   `test_evolve_domain_store.py` + `test_evolution_restart_replay_pg.py` →
   **70 passed, 0 skipped** (previously 51 passed / 16 PG-skipped without
   the DSN). Covers: fault after each finalize publication boundary
   (`test_hard_kill_after_each_finalize_boundary_recovers_exactly_once`),
   mid-finalize kill retried transparently after compensated restore,
   faulted finalize fails closed across restart, committed finalize
   idempotent across restart, death between committed snapshot and marker
   refuses honestly, losing-replica committed-score fencing,
   incompatible-receipt refusal before local mutation, admission-snapshot
   supersession, culled-genome receipt replay, and the PG concurrent
   publishers race (`test_pg_concurrent_publishers_fence_on_one_row`: two
   independent pools race one publication row, exactly one insert wins).
3. `test_evolution_canonical_graph.py` + `test_evolution_service.py` →
   **54 passed** (recovered battle/finalize NodeRun reuse without double
   recording, finalize partial-mutation blocks automatic retry).
4. `test_evolution_startup_wiring.py` + `test_evolution_recovery_cadence.py`
   + `test_evolution_cadence_charter.py` → **31 passed** (production
   startup wiring and cadence contract).
5. Evolve neighborhood suites (cadence charter, executor provenance, model
   correlation, persisted pair plan, domain retention,
   `maistro-evolve/test_domain_reconstruction.py`) → **54 passed**.
6. `uv run pytest tests/cross_product_parity -q` → **26 passed**: the strict
   #459 Evolve→Conductor scenario executes `run_canonical_evolution_cycle`
   → `run_durable_graph` over the supported durable spine plus the durable
   publication ledger (real durable records, not doubles).
7. `uv run ruff check .` → all checks passed; `uv run ruff format --check .`
   → 7725 files already formatted.

## Acceptance mapping (issue #1064)

- Stable logical publication identity bound to run/node-run: battle and
  finalize publication rows keyed `(workspace_id, effect_kind, node_run_id,
  benchmark)` — evidence 1/2.
- Kill after `record_battle` before Attempt completion → exactly one
  battle/counter/Elo update — evidence 1 (`..._resumes_exactly_once`, both
  sqlite and PG legs) and the distinct-process leg.
- Fault after each finalize boundary → no double cull/breed/self-improve/
  cycle-advance/migrate/lineage — evidence 2
  (`test_hard_kill_after_each_finalize_boundary_recovers_exactly_once`).
- Failed Attempt cannot silently advance domain: committed/faulted marker
  dispositions, `FinalizeReconciliationRequired` fail-closed — evidence 2/3.
- Fresh logical cycle not suppressed: recovered keys are per-NodeRun; the
  restart test publishes a NEW battle for a fresh NodeRun (journal 2→3) —
  evidence 2 (`test_process_death_between_journal_and_attempt_resumes_
  exactly_once`, final block).
- Persisted Runs rediscovered/resumed after restart via shipped resolver,
  no original closure/request/`EvolutionCycle` needed — evidence 1 leg 3
  (child process) + evidence 4.
- Missing/non-durable prerequisites → explicit blocked/terminal disposition,
  never indefinite QUEUED/RUNNING and never false COMPLETED — evidence 2
  (`test_stranded_evolution_run_is_isolated_and_retried_when_population_
  does_not_match`, `EvolveRecoveryBlocked` tests).
- Byte/semantic match uninterrupted vs crash+resume with fresh PG
  connections — evidence 1 (fresh pool per leg, distinct process asserts
  exported population + tournament signature equality).
- Multi-replica fencing — evidence 2 (PG two-pool insert race; lease/fence
  reclaim path in the restart tests) + exact-membership refusal.
- #459 strict scenario over a real durable store — evidence 6.

Residual (explicitly outside this lane's writer authority): posting the
closeout comment with the exact SHA on #1064, the #947/#1534 review-thread
disposition closeout, and issue closure are GitHub mutations this lane is
prohibited from performing. `scripts/check-suite-inventory.py` reports the
pre-existing environmental collection errors in `extensions/reference-*` and
`packages/maistro-ext-harness/tests` (Node-toolchain suites), identical on
the untouched develop base — no inventory delta from this note.
