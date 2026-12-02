---
inventory-delta:
  packages/hive-conductor/backend/tests: +4
---
# auto-51-recert-51

Verification-only recert lane for #51 (M1-C3 Evolve convergence) at
`develop@4f2ea7c4a4ea` — which descends from the certification contract's
floor `develop@f4579ae07bbf` (the contract names that SHA "or later") and
contains the audit fix work it requires (#1299/#1534/#1545/#2291 plus the
merged #2618 convergence implementation and the accepted ADR-113026-8c41
charter). The first pass added nothing; the second pass (this note's `+4`) adds
`test_evolution_executor_provenance.py`, which closes the one acceptance clause
nothing in the tree could previously prove — that the
`executor: "durable_graph"` marker *survives restart and reaches an observer*,
rather than merely existing on the object admission returned. No production
file was edited in either pass; everything below was executed in this worktree
at this SHA, with the PostgreSQL restart legs live against a migrated
pgvector/pg18 server (`MAISTRO_TEST_PG_DSN`, alembic `075` head) rather than
skipped.

## What the added suite proves (`+4`, round 2)

`packages/hive-conductor/backend/tests/test_evolution_executor_provenance.py`

| Case | Observation channel it pins |
|------|-----------------------------|
| `test_executor_marker_survives_a_restarted_process` | the writer's connection closes; a second `SqliteRunStore` over the same durable file re-reads the Run and the whole admission provenance is identical (`_admitted_by_evolve` still accepts it) |
| `test_executor_marker_identical_through_recovered_run` | the #1064 worst window (battle row committed, process gone before the Attempt terminal), resumed by the shipped `resume_due_graph_runs` + `_recovery_resolver`; the terminalized Run's provenance is byte-identical to the stranded one — recovery neither re-derives nor drops the owner |
| `test_executor_marker_identical_in_a_distinct_os_process` | a child interpreter that receives only the workspace id, Run id and durable directory reports the persisted provenance; the parent compares it for equality against what admission wrote |
| `test_executor_marker_reaches_the_conductor_inspection_door` | Conductor's single authorization door (#1036): `dag_run_inspection.canonical_runs_for` answers the marker for the Workspace member — identical to admission — while `visible_run_detail` answers by canonical id with its NodeRun/Attempt evidence, and an out-of-Workspace observer's read comes back empty rather than inventing a Run |

Mutation evidence (each run executed at this SHA, then reverted):

- deleting the `"executor": "durable_graph"` line from
  `services/evolution_graph.py:1462` fails all four new cases *and*
  `test_cycle_is_one_run_with_evaluation_battle_finalization_attempts`
  (5 failed) — the new cases name the admission stamp, not a tautology;
- stripping provenance in `ScopedRunReader._lookup_run` fails
  `test_executor_marker_reaches_the_conductor_inspection_door` alone (1 failed,
  3 passed) — that case really travels the inspection door rather than the
  store the other three read.

## Executed evidence per acceptance criterion

- Evolve battery: **210 passed, 0 skipped** (14 files: the 13 below plus the
  new `test_evolution_executor_provenance.py` —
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
  admission (`test_evolution_canonical_graph.py:254`), genome `evaluation_runs` refs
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
- executor marker survives restart/inspection: the four cases in
  `test_evolution_executor_provenance.py` (table above) read the marker off the
  persisted Run after a reopened durable spine, after the shipped recovery seam
  terminalizes a killed Run, inside a distinct OS process, and through
  Conductor's #1036 authorization door. The "identical through #1036/#459
  observations" clause is proven for both observation channels this repo
  actually ships — `dag_run_inspection` for #1036 and the executed
  Evolve→Conductor parity scenario for #459; the *issues* #1036/#459 remain
  open for their own unrelated closeout work, which this lane cannot and does
  not claim.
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
- #947 review threads: **6 of 7** bot threads carry an explicit disposition
  reply (2026-09-21) mapping to #1064/#1065/#1066, and the fixes they name are
  the code exercised by the passing battery above. The seventh — thread root
  `3900548443`, "Record the durable executor on admitted Evolve runs" — is
  fixed in code (`evolution_graph.py:1462`) and now pinned by four executed
  cases, but it carries **no GitHub disposition reply**: the captured
  `pulls/947/comments` payload shows that thread with exactly one message. The
  landed note `docs/testing/inventory-notes/auto-51-a61d.md:107-114` recorded
  the same residual and assigned the reply to a maintainer; a lane may not post
  it, so this remains an open process item for #51's closeout, not a code gap.
- No Evolve-private universal runtime: the only remaining service seam is
  the thin `evolution.py`/`evolution_graph.py`/`evolution_recovery.py`/
  `evolve_domain_store.py` set delegating every cycle to canonical
  `run_durable_graph` admission; `grep maistro_evolve` over
  `packages/maistro-core/src` hits only two prose comments (no import), and
  `packages/maistro-evolve/src` contains no graph/Run executor of its own and
  no `while True` driver loop; `scripts/check-execution-lifecycles.py`
  (base `4f2ea7c4a4ea` vs candidate `881545fea674`): 19 classified lifecycles,
  no new island; `scripts/check-m1-convergence-freeze.py --base
  4f2ea7c4a4eaf26b452d29de15010efa3c000339` (CI's exact argument): "no
  unapproved new architecture island"; `check-cross-package-imports.py` and
  `check-dependency-namespaces.py` ok.
- #459 cross-product spine parity is an executed Evolve→Conductor scenario
  here, not the `ScenarioAbstained` stub the 2026-11-22 audit recorded:
  `uv run pytest tests/cross_product_parity` **26 passed** including
  `test_evolve_has_canonical_run_identity_and_shared_inspection_seams` and
  `test_evolve_required_scenario_emits_strict_closeout_evidence`, whose
  `_evolve_conductor_scenario` runs the shipped
  `run_canonical_evolution_cycle` over the real durable spine and observes it
  through Conductor's inspection seam (`REAL_SCENARIO_EVIDENCE: evolve-conductor`,
  exactly-once battle/finalize ledger rows, zero projection rows, foreign
  observer refused).

## CI-exact gates at this SHA

`ruff check .` clean; `ruff format --check .` clean (7557 files);
`scripts/check-suite-inventory.py` ok (21 suites, 38756 node IDs, 0 duplicate
test identities) — round 1 ran it after `uv sync --locked --extra dev` repaired
a stale venv that had the extension suites failing collection; round 2
re-collected every suite after the new file landed and recorded the `+4` delta
with `--update --note auto-51-recert-51`.
`scripts/check-doc-links.py` (3776 markdown files, 0 broken),
`scripts/check-backlog-consistency.py` (167 items),
`scripts/check-contract-markers.py` (every claim evidenced or recorded),
`scripts/check-execution-lifecycles.py`, `scripts/check-cross-package-imports.py`
and `scripts/check-m1-convergence-freeze.py --base <develop>` all ok at this SHA.

## Round 2 re-execution (after `+4` landed)

- Whole Conductor backend suite: `uv run pytest packages/hive-conductor/backend/tests`
  → **4855 passed, 39 skipped** in 345s with `MAISTRO_TEST_PG_DSN` live — the new
  module changes nothing for its 4890 siblings.
- `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate
  4f2ea7c4a4ea…` → exit 0 ("every criterion this change declares is proven"; 0
  criteria added or newly claimed), and it left `quality/ac-state.json`
  byte-identical (`git status` clean afterwards).
- Branch coverage of the new file measured the way CI produces it
  (`coverage run --branch --source=packages/hive-conductor/backend`): 173
  statements, 0 missed, one partial arc on the `sys.path` guard — and
  `/tests/` paths are exempt from `scripts/check-diff-coverage.py` by design
  ("test code is the evidence, not the thing evidenced").
- `tests/cross_product_parity` in CI's dev mode: **26 passed**.

## Not this lane, found while checking #459

`REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 MAISTRO_PARITY_STRICT=1 uv run pytest
tests/cross_product_parity` and `uv run python scripts/run-m1-closeout.py` both
fail on the **#463 golden-observation** scenario: the harness forbids the token
`assert_matches_golden("builders", "retry_keeps_logical_run",
scenario["example_observation"])`, which is still present at
tests/cross_product_parity/test_cross_product_parity.py:1401 **at the lane base
`4f2ea7c4a4ea`** (`git show 4f2ea7c4a4ea:…` prints the same line), so it is
pre-existing and untouched here (`git diff --stat 4f2ea7c4a4ea HEAD --
tests/cross_product_parity scripts/ quality/` is empty). The strict workflow
says as much: "It is expected to fail today on the CONDUCTOR_INSPECTION blocker
(#1036)" and it is `workflow_dispatch`-only, so it gates nothing on this PR. The
Evolve scenario itself reports `M1_PARITY_EVIDENCE {"scenario":
"evolve-cycle-to-conductor", "executed": true, "status": "PASSED"}`.
