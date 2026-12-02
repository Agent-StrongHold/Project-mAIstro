---
inventory-delta:
  packages/hive-conductor/backend/tests: 0
---
# auto-51-recert-51

Verification-only recert lane for #51 (M1-C3 Evolve convergence) at
`develop@4f2ea7c4a4ea` — which descends from the certification contract's
floor `develop@f4579ae07bbf` (the contract names that SHA "or later") and
contains the audit fix work it requires (#1299/#1534/#1545/#2291 plus the
merged #2618 convergence implementation and the accepted ADR-113026-8c41
charter). No test was added and no production file was edited: the lane
contributes zero collected cases (`inventory-delta: 0` above); everything
below was executed in this worktree at this SHA, with the PostgreSQL restart
legs live against a migrated pgvector/pg18 server
(`MAISTRO_TEST_PG_DSN`, alembic `075` head) instead of skipped.

## Executed evidence per acceptance criterion

- Evolve battery: **206 passed, 0 skipped** (13 files:
  `test_evolution_canonical_graph.py`, `test_evolution_restart_replay.py`,
  `test_evolution_restart_replay_pg.py`, `test_evolution_cadence_charter.py`,
  `test_evolution_recovery.py`, `test_evolution_recovery_cadence.py`,
  `test_evolution_service.py`, `test_evolution_startup_wiring.py`,
  `test_evolution_persisted_pair_plan.py`,
  `test_evolution_canonical_edge_cases.py`,
  `test_evolution_model_correlation.py`, `test_evolve_domain_store.py`,
  `test_evolve_domain_retention.py`); domain library
  `packages/maistro-evolve/tests` **1211 passed, 12 skipped** (PG-gated rows
  outside this lane's scope).
- cycles/battles in canonical Run history; executor marker; lineage:
  `test_cycle_is_one_run_with_evaluation_battle_finalization_attempts` — one
  canonical Run with evaluate/plan/battle/finalize NodeRuns and distinct
  Attempts, `stored.provenance["executor"] == "durable_graph"` stamped at
  admission (assertion at test line 251), genome `evaluation_runs` refs
  carrying run/attempt ids, child `source_evaluation_runs` referencing the
  source evaluation Run.
- retries/failures create Attempts, never overwrite scores:
  `test_recovered_battle_node_run_reuses_published_result_without_double_recording`
  (fresh `attempt-after-recovery` beneath the same battle NodeRun leaves
  total battles and Elo unchanged),
  `test_recovered_evaluation_node_run_reuses_published_score_without_reevaluation`
  (published score and original attempt id retained, no re-evaluation),
  `test_process_death_between_journal_and_attempt_resumes_exactly_once`
  (killed mid-battle process; recovery replays each journal row exactly
  once; final Elo/fitness equal to the uninterrupted reference).
- #1064 crash/restart/fault-injection, incl. distinct OS process:
  `test_evolution_restart_replay.py` + `_pg.py` over a real server —
  `test_pg_distinct_os_process_recovers_killed_run` completes the killed Run
  from a child interpreter sharing nothing but PostgreSQL; sqlite legs cover
  admission/committed/faulted finalize boundaries
  (`test_committed_finalize_is_idempotent_across_restart`,
  `test_faulted_finalize_fails_closed_across_restart_with_compensated_domain`,
  `test_hard_kill_mid_finalize_retries_transparently_after_compensated_restore`,
  `test_death_between_committed_snapshot_and_marker_refuses_honestly`). The
  #1064 *issue* remains formally open pending its own closeout; that closure
  is a separate issue action this lane does not perform.
- #1065 frozen membership/concurrency: `test_seeding_during_evaluation_cannot_expand_frozen_pair_plan`,
  `test_post_seed_during_real_cycle_is_admitted_after_pair_plan`,
  `test_post_seed_during_battle_traversal_cannot_change_persisted_pairs`,
  `test_racing_post_cycle_requests_persist_separate_canonical_plans`,
  `test_persisted_pair_output_reconstructs_each_battle_worker`,
  `test_tournament_work_rejects_pair_plan_beyond_graph_capacity`.
- #1066 truthful availability/distinct failure projection:
  `test_cycle_route_projects_real_canonical_failures`,
  `test_unavailable_cycle_is_distinguishable_from_execution_failure`,
  `test_canonical_run_failure_projects_identity_status_and_diagnostic`,
  `test_stub_engine_is_domain_state_only_and_bridge_degradation_is_not_executable`;
  `/status` reports honest separated fields (`running` = executable
  availability, `cadence_authorized`/`cadence_authority_reason`).
- Background actor (ADR-113026-8c41, accepted 2026-11-30) through the real
  admission guard and cadence/status path — no actor injection, no bypass:
  11 charter tests (`test_evolution_cadence_charter.py`) covering absent /
  foreign-scope / incomplete / denied / valid / revoked / admitted-then-failed
  / manual-actor-independent / three unresolvable fail-closed rows; refusals
  spawn no Run and dispatch no model call, the valid case yields a Run with
  `actor_principal_id == "svc-evolution-cadence"` in the chartered workspace.
- #947 review threads: all seven bot threads carry explicit disposition
  comments (2026-09-21) mapping to #1064/#1065/#1066, and the fixes they
  name are the code exercised by the passing battery above.
- No Evolve-private universal runtime: the only remaining service seam is
  the thin `evolution.py`/`evolution_graph.py`/`evolution_recovery.py`/
  `evolve_domain_store.py` set delegating every cycle to canonical
  `run_durable_graph` admission; `maistro.graph` carries no maistro_evolve
  dependency; `scripts/check-execution-lifecycles.py` vs the pre-landing
  base `e32765e545`: 19 classified lifecycles, no new island;
  `scripts/check-m1-convergence-freeze.py --base e32765e545`: clean.

## CI-exact gates at this SHA

`ruff check .` clean; `ruff format --check .` clean (7555 files);
`scripts/check-suite-inventory.py` ok (21 suites) — run after
`uv sync --locked --extra dev` repaired a stale venv that had the extension
suites failing collection; `scripts/check-doc-links.py`,
`scripts/check-backlog-consistency.py` ok.
