---
inventory-delta:
  packages/hive-conductor/backend/tests: 0
---
# auto-51-a61d

The branch's original implement round (2046e1f47, September) added three
canonical Evolve recovery/projection cases on top of the then-current
develop. The lane's declared develop base (e32765e545, the #2609
background-actor/readiness contract) landed strictly richer implementations
of the same behaviors (#1299/#1534/#1545/#2291), so the reconciliation merge
into the lane resolved all six conflicted product/test files to the base's
versions and the branch's own cases were superseded rather than kept. The
reconciled lane therefore contributes zero collected cases of its own; the
audit-contract coverage now lives in the base's evolution battery
(`test_evolution_canonical_graph.py`, `test_evolution_recovery.py`,
`test_evolution_restart_replay*.py`, `test_evolution_cadence_charter.py`,
`test_evolve_domain_store.py`, and related files). See the verification
record below.

## Verification record (lane L51 recert, base e32765e545, merge 0fb4ac1b3)

Executed at merge commit `0fb4ac1b3`, whose tree is content-identical to the
declared develop base `e32765e545` (`#2609` readiness contract; it descends
FROM `develop@f4579ae07bbf` — `git merge-base --is-ancestor f4579ae07bbf
e32765e545` holds, six commits later — so it satisfies the 2026-11-30
certification pass's "at `develop@f4579ae07bbf` or later" requirement) except
this docs-only note. Every citation below was executed in this worktree, not
inherited, and re-executed at this record's own commit `1901439e1` in the
recert round: Evolve battery **206 passed, 0 skipped** (PG DSN on the shared
pg18 `075` server), ruff check/format clean, suite-inventory ok (21 suites),
execution-lifecycles ok (3 CANONICAL / 6 CONVERGE / 8 DOMAIN / 2 PROJECTION),
M1 convergence freeze clean vs `e32765e545`, doc links ok, parity `-k evolve`
2 passed, and the seven named AC tests re-selected individually: 7 passed.

- `uv run ruff check .` / `ruff format --check .`: clean.
- `scripts/check-suite-inventory.py`: ok (21 suites, 38702 node IDs) after
  correcting this note's superseded `+11` delta to `0`.
- `scripts/check-execution-lifecycles.py`: ok (19 lifecycles: 3 CANONICAL,
  6 CONVERGE, 8 DOMAIN, 2 PROJECTION).
- `scripts/check-m1-convergence-freeze.py --base e32765e545`: no unapproved
  new architecture island.
- `scripts/check-doc-links.py`: ok.
- Full backend suite with `MAISTRO_TEST_PG_DSN` on a disposable pg18 server
  migrated to head `075`: **4847 passed, 39 skipped** (all 39 are documented
  environmental skips: `MAISTRO_TEST_DATABASE_URL` suites, unbuilt frontend,
  two-process sharing).
- Evolve certification battery (13 `test_evolution*`/`test_evolve_domain*`
  files, PG DSN set): **206 passed, 0 skipped**, including the PostgreSQL
  restart-replay twins.
- `tests/cross_product_parity/test_cross_product_parity.py -k evolve`:
  2 passed (`test_evolve_has_canonical_run_identity_and_shared_inspection_seams`,
  `test_evolve_required_scenario_emits_strict_closeout_evidence` — the strict
  #459 executable Evolve scenario over `SqliteEvolveDomainStore`).

Acceptance mapping (issue #51):

- cycles/battles in canonical Run history -> canonical-graph battery asserts
  one Run with `evolve-evaluate-*`/`evolve-plan-pairs`/`evolve-battle-*`/
  `evolve-finalize` NodeRuns over durable stores; the parity scenario
  observation carries `evolve-battle*` node_run ids.
- retries/failures create Attempts, never overwrite scores ->
  `test_failed_evaluation_attempt_does_not_publish_partial_scores`,
  `test_process_death_between_journal_and_attempt_resumes_exactly_once`,
  durable receipts SET-not-refolded (`evolution_graph.py` durable receipt
  comments).
- candidate lineage references source evaluation Runs -> finalize lineage
  provenance asserted in the canonical-graph battery and the parity
  observation validator.
- Evolve domain state separate from execution lifecycle -> domain lives in
  `PopulationStore`/`EvolveDomainStore` publication ledger; the
  execution-lifecycles gate classifies them DOMAIN vs CANONICAL.
- no Evolve-private universal runtime -> product execution delegates to
  `run_durable_graph`; `maistro-evolve` ships domain stores plus a CLI
  benchmark runner only (no scheduler/task primitives).
- #1064 crash/restart/fault-injection, no double publication ->
  restart-replay battery: exactly-once journal/attempt resume, idempotent
  committed finalize across restart, hard-kill at each finalize boundary,
  fail-closed faulted finalize with compensated restore, losing battle
  replica adopts committed scores, and the PostgreSQL twins over the
  production spine (`test_pg_distinct_os_process_recovers_killed_run`).
- #1065 concurrency -> membership-hash frozen pair plans
  (`test_persisted_pair_output_reconstructs_each_battle_worker`),
  `test_recovery_is_blocked_when_live_population_gained_genomes_after_admission`,
  finalization gated on committed evidence and never skipped while the Run
  reports COMPLETED
  (`test_committed_finalize_before_attempt_terminal_completes_across_restart`).
- #1066 truthful status + distinct failed-Run projection ->
  `CanonicalExecutionUnavailable` availability reporting and the cadence
  charter battery (`test_admitted_run_failure_remains_a_run_failure`, honest
  status without a charter).
- executor marker at admission -> `services/evolution_graph.py` stamps
  `"executor": "durable_graph"` into Evolve admission provenance, and the
  canonical executor merges the marker over any caller value
  (`maistro/graph/durable_runs/executor.py` admission path), so it cannot be
  erased by later adoption; it persists inside the durable Run payload
  observed across restart legs and through the strict #459 closeout seams.
- background-actor regression ACs -> the base's charter decision table
  (`EVOLUTION_CADENCE_PRINCIPAL_ID`, grant/scope/workspace validation):
  absent/foreign/denied/revoked charters yield no Run and honest cadence
  status; a valid charter admits with chartered provenance; manual actor
  stays usable; fail-closed refusal without a workspace.

Residual (process-side, not executable from this tree): the explicit owner
acceptance of the #2609 charter contract and issue closure itself remain
maintainer actions; a lane verdict does not close #51 (see the 2026-11-30
certification note). #947 review threads: 6 of 7 bot threads already carry
posted dispositions (tracked to #1064/#1065/#1066, fixed by #1299/#1300 and
the #1064-1065 PR); the seventh — the executor-provenance thread (review
comment `3900548443`) the issue body deliberately retains on this parent —
is fixed in this tree with evidence (`evolution_graph.py:1462` admission
marker, executor merge-over-caller in `durable_runs/executor.py`, assertion
at `test_evolution_canonical_graph.py:254`), but its GitHub disposition
reply can only be posted by a maintainer.
