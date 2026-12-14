# #2724: bounded scanner-safety coverage at `a9f2e60b3c`

**BLOCKED — partial implementation handoff, not production certification.**

Candidate: `a9f2e60b3c5d1888a8e9a5ca31c7fecd4f67f19c`.
Job: `f07e9ad67d08453da0ab60d7eb8296a8`; raw logs are in that job's
`validation/` directory. No driver `check-*.log` files were supplied. Initial
worktree was clean; all prior commits were preserved. No GitHub mutations.

## Independently completed change

Prior rounds repeatedly validated unchanged blockers. This round instead adds
two scanner-safety nodes to the existing shipped-ASGI vector suite, plus the
required `2724-a10-successful-scanner-get-inertness.md` inventory note (+2).
The older anonymous scanner test returns 400 before gateway resolution; it
cannot detect consumption after a successful GET. Repeated GETs with matching
contact/CSRF headers now exercise both view (200) and settlement (405), require
an unchanged complete invite snapshot and no settlements, then prove an explicit
POST still consumes exactly one use and records exactly the submitted answer.

An in-process `resolve` mutation that calls `record_use` yields **2 failures**:
view detects `uses: 1` vs `0`; the settlement-method case's POST control gets
404 instead of 201. No production files were mutated. A separate GET-route
registration mutation was **not validated**: the first launcher could not import
`maistro_server` before pytest setup; the corrected launcher found no settlement
route in the app's direct route list. Both stopped before tests. No mutation
claim is made for them; the unmodified 405 is directly exercised.

## Executed validation

All Python commands use `uv run`; pytest scope is restricted to the relevant
files/packages, not the full monorepo. Full command arguments are below.

| Command | Observed result |
| --- | --- |
| `pytest tests/test_external_interaction_production_vectors_2724.py -k scanner_get -q --tb=short` | 3 passed (anonymous control + 2 new nodes) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -x -q` | 316 passed / 4 xfailed |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; exact candidate SHA above; ADMISSIBLE 9/9; `certified=false`, `missing=[]` |
| Same checker `--gate` | exit 1; certification refused |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=line` | exit 1; 4 failed / 24 passed: copied-contact reveal + settlement, invite reconstruction, suspending-store race |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -x -q -rs` | 13 passed / 1 xfailed / zero skipped |
| `pytest packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py --runxfail -q --tb=line` | exit 1; 1 failed / 1 passed: multi-hop successors blocked until human answer; single-hop control passes |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 1074 passed / 76 skipped / 4 xfailed |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | 169 passed / 5250 deselected |
| `ruff check .`; `ruff format --check .`; `python scripts/check-suite-inventory.py --suite tests/` | exit 0; inventory 7538 nodes matches (+2) |
| `python scripts/check-{suite-inventory,doc-links,merge-markers,backlog-consistency,test-duplicates,contract-markers}.py` (each separately, no arguments) | all six exit 0 |
| `git diff --check` | exit 0 |

Both PG commands explicitly set `MAISTRO_REQUIRE_PG_LEGS=1` and
`MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721`.
The running local `maistro-test-2721-pg` reports Alembic version `076`.
These are real PostgreSQL stores with independent pools, not deployed HTTP
replicas or an Entra/Google environment.

## AC disposition and source evidence

- **AC1 — NOT MET.** Local no-account/replay/revocation/race checks pass, but
  copied-contact GET 200 / POST 201 bypasses verified identity
  (`api/interactions.py:361,404`). Store reconstruction loses the old invite
  (404 vs fresh 200); startup still wires `InMemoryInteractionInviteStore`
  (`main.py:798`). Suspending-store probe records eight settlements for one
  use; that double is a seam requirement, not shipped durable composition.
  Real-PG multi-hop requirement fails: independent-2/3 finish only after
  answer (`test_pg_external_settlement_replicas.py:653`), consistent with
  deferred-successor semantics (`authoritative_fold.py:517`). Deployed
  restart/cross-replica HTTP lifecycle **UNVERIFIED**.
- **AC2 — PARTIAL.** Local tenant, contact, payload, malicious-shape and scanner
  checks execute; the added nodes prove GET method safety even after successful
  reveal, not identity assurance. PG cancellation seam executes. Provider
  weak-factor enforcement, signing and deployed cancellation **UNVERIFIED**.
- **AC3 — local regression executed.** Selected core/server 1074 passed and
  Hive 169 passed. The 76 skips and 4 xfails are not passes. Hosted CI
  preservation **UNVERIFIED**.
- **AC4 — PARTIAL.** Exact committed candidate and executable local commands
  published here. Hosted CI, provider-backed deployment and UAT **UNVERIFIED**;
  no such artifacts supplied or generated locally.
- **DoD — NOT MET.** Strict gate refuses certification. This change adds tests
  only: no scheduler, Goal store, execution/event/authorization authority,
  ledger or grant changes. ADR-081426-1f7c, ADR-082826-d9f5 and
  ADR-090726-9a4e were read; canonical `Goal -> Graph -> Run -> NodeRun -> Attempt`
  remains untouched. Epic slice 7 explicitly adds no feature scope, so identity,
  durability and continuation prerequisites are not reimplemented in A10.

Progress: checked 1 issue; independently completed 1 bounded coverage increment;
certified 0; skipped 0 issues. Five unmet requirement nodes remain. Next: material
verified-principal/durable canonical integration, then actual deployment and
hosted CI/UAT. Re-running the unchanged production path cannot lift this hold.
