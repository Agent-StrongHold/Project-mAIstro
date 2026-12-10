# #2724: verifier/writer reproduction at `388678a059`

**BLOCKED — standing upstream-dependency hold; no product change this round.**

Candidate: `388678a0594ccc987a912506d96a529af4adf5ea` (docs-only increment over
`a9f2e60b3c5d1888a8e9a5ca31c7fecd4f67f19c` — zero non-docs files differ).
Job: `6a6d9a6aa88941be9f61ca46ff4a6a62`. No driver `check-*.log` files were
supplied in the job directory, so the full battery was re-executed fresh by the
writer at this exact SHA. Incoming prior result flagged "acceptance criteria not
yet proven" after a token-limit death with zero work; this round supplies the
missing executed evidence. Initial worktree was clean; all prior commits were
preserved. No GitHub mutations.

## Sync re-diagnosis

`git fetch origin` run this round: `origin/develop` still exactly
`47fe63e702418cf271e00f80511f27ace619173c`; lane **126 ahead / 0 behind**;
merge-base equals the develop tip — nothing to merge. The incoming BLOCKED is
the standing upstream-dependency hold, **not** a develop sync conflict.

Dispatch snapshot (captured 2026-12-10T05:24Z): issue #2724 open, all nine
prerequisite issues (#2705, #2706, #2707, #2712, #2713, #2719, #2720, #2721,
#2722) open, 26 open PRs with no A2 (#2706) or A8 (#2721) PR among them,
`linked_pr_heads` empty, timeline bot markers only.

## Executed validation

All Python commands use `uv run`; pytest scope is restricted to the relevant
files/packages, not the full monorepo. Observed results at this exact SHA:

| Command | Observed result |
| --- | --- |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | 316 passed / 4 xfailed |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; SHA above; ADMISSIBLE; landed 9 / partial 0 / absent 0; `certified=false`, `missing=[]` |
| Same checker `--gate` | exit 1; certification refused |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=line` | exit 1; 4 failed / 24 passed: copied-contact reveal + settlement, invite reconstruction, suspending-store race |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -x -q -rs` | 13 passed / 1 xfailed / zero skipped |
| `pytest packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py --runxfail -q --tb=line` | exit 1; 1 failed / 1 passed: multi-hop independent-branch requirement fails; single-hop control passes |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 1074 passed / 76 skipped / 4 xfailed |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | 169 passed / 5250 deselected |
| `ruff check .`; `ruff format --check .` | exit 0; 7979 files formatted |
| `python scripts/check-suite-inventory.py --suite tests/` | exit 0; 7538 nodes match recorded inventory |
| `python scripts/check-{suite-inventory,doc-links,merge-markers,backlog-consistency,test-duplicates,contract-markers}.py` (each separately) | all six exit 0 |
| `git diff --check` | exit 0 |

Both PG commands set `MAISTRO_REQUIRE_PG_LEGS=1` and
`MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721`
against the still-running local `maistro-test-2721-pg` container. These are real
PostgreSQL stores, not deployed HTTP replicas or an Entra/Google environment.

## Blocker sites re-read first-hand at this SHA

- `packages/maistro-server/src/maistro_server/api/interactions.py:63,357` —
  external door trusts the self-asserted `X-External-Identity` header (copied
  contact GET 200 / POST 201); verified-principal wiring is A2 (#2706)'s
  unlanded work.
- `packages/maistro-server/src/maistro_server/main.py:798` — startup still wires
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())`;
  `packages/maistro-core/src/maistro/interactions/store.py:106` remains the only
  implementation — durable invite store is A8 (#2721)'s unlanded work.
- `authenticate_external_principal` has zero references under `packages/*/src`;
  the seam exists only in the sibling reference app
  (`packages/hive-conductor/backend/services/oauth_login.py:632`), confirming the
  no-parallel-authority boundary.

## AC disposition

- **AC1 — NOT MET.** Local no-account/replay/revocation/race checks pass; the
  four `--runxfail` requirement nodes and the real-PG multi-hop failure reproduce
  exactly as documented. Deployed restart/cross-replica HTTP lifecycle
  **UNVERIFIED**.
- **AC2 — PARTIAL.** Tenant, contact, payload, malicious-shape, scanner-GET
  (including the successful-reveal inertness nodes added at `a9f2e60b3c`) and
  cancellation checks execute locally; provider weak-factor enforcement, signing
  and deployed cancellation **UNVERIFIED**.
- **AC3 — local regression executed.** Core/server HITL 1074 passed / 76
  skipped / 4 xfailed; Hive 169 passed. Hosted CI preservation **UNVERIFIED**.
- **AC4 — PARTIAL.** Exact committed candidate and executable local commands
  published here. Hosted CI, provider-backed deployment and UAT **UNVERIFIED**;
  no such artifacts supplied or generated locally.
- **DoD — NOT MET.** Strict gate refuses certification at this SHA. No test,
  production, gate, ledger or grant changes were made this round; ADR-081426-1f7c,
  ADR-082826-d9f5 and ADR-090726-9a4e were read; canonical
  `Goal -> Graph -> Run -> NodeRun -> Attempt` remains untouched.

Progress: checked 1 issue; certified 0; skipped 0. Five unmet requirement nodes
remain unchanged. Next: material verified-principal/durable canonical
integration (A2/A8), then actual deployment and hosted CI/UAT evidence.
Re-running the unchanged production path cannot lift this hold.
