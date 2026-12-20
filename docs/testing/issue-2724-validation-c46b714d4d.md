# #2724: verifier/writer reproduction at `c46b714d4d`

**BLOCKED — standing upstream-dependency hold; no product change this round.**

Candidate: `c46b714d4d6951515d704e73e89e16c4cbe70cfa` (one commit over
`a6afc1b76d` — five request-refusal state-safety vectors plus an inventory
note; no production source changed). Job:
`78e329340d4b4a9cb1d8c648339af630`. No driver `check-*.log` files were
supplied (the prior job died on a provider 404 before running any check), so
the full battery was re-executed fresh by the writer at this exact SHA.
Incoming prior result carried no findings to reconcile. Initial worktree was
clean; all prior commits preserved. No GitHub mutations.

## Sync re-diagnosis

`git fetch origin` run this round: `origin/develop` still exactly
`47fe63e702418cf271e00f80511f27ace619173c`; lane **128 ahead / 0 behind**;
merge-base equals the develop tip — nothing to merge. The incoming failure is
the standing upstream-dependency hold (provider death), **not** a develop sync
conflict.

Dispatch snapshot (captured 2026-12-10T06:35Z): issue #2724 open, all nine
prerequisite issues (#2705, #2706, #2707, #2712, #2713, #2719, #2720, #2721,
#2722) open, 26 open PRs with no A2 (#2706) or A8 (#2721) PR among them,
`linked_pr_heads` empty, 278 issue comments are progress bot markers only.

## Executed validation

All Python commands use `uv run`; pytest scope is restricted to the relevant
files/packages, not the full monorepo. Observed results at this exact SHA:

| Command | Observed result |
| --- | --- |
| `pytest tests/test_external_interaction_production_vectors_2724.py -k refused_submission -q` | **5 passed** (new head-commit vectors) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **321 passed / 4 xfailed** (316 + 5 new, as the head commit claims) |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; SHA above; verdict ADMISSIBLE; landed **9 / partial 0 / absent 0**; `certified=false`, `missing=[]` |
| Same checker `--gate` | exit **1**; certification refused |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=line` | exit 1; **4 failed / 29 passed**: copied-contact reveal + settlement, invite reconstruction, suspending-store race (24 passing controls + 5 new refusal-state controls, same 4 requirement failures) |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q -rs` with `MAISTRO_REQUIRE_PG_LEGS=1 MAISTRO_TEST_PG_DSN=...` | **13 passed / 1 xfailed / zero skipped** |
| Same human-branch file `--runxfail` | exit 1; **1 failed / 1 passed**: multi-hop requirement fails; single-hop control passes |
| Same PG files with `MAISTRO_REQUIRE_PG_LEGS=1` and no DSN | errors out (fail-loud), exit 1 — the unexecuted-leg convention holds |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` with the PG DSN set | **1150 passed / 4 xfailed / zero skipped** (= the previously recorded 1074 passed + 76 formerly-skipped PG legs now executed with a DSN) |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed** / 5250 deselected |
| `ruff check .`; `ruff format --check .` | exit 0; 7981 files formatted |
| `python scripts/check-suite-inventory.py --suite tests/` | exit 0; inventory matches recorded baseline (delta-based accounting covers the +5) |
| `python scripts/check-{suite-inventory,doc-links,merge-markers,backlog-consistency,test-duplicates,contract-markers}.py` (each separately) | all six exit 0 |
| `git diff --check` | exit 0 |

PG commands ran against the restarted `maistro-test-2721-pg` container at
alembic `076` (verified via `alembic_version` inside the container). These are
real PostgreSQL stores, not deployed HTTP replicas or an Entra/Google
environment.

## Blocker sites re-read first-hand at this SHA

- `packages/maistro-server/src/maistro_server/api/interactions.py` — external
  door trusts the self-asserted `X-External-Identity` header
  (`EXTERNAL_IDENTITY_HEADER`, applied at the request boundary); verified-
  principal wiring is A2 (#2706)'s unlanded work.
- `packages/maistro-server/src/maistro_server/main.py:798` — startup wires
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())`;
  `packages/maistro-core/src/maistro/interactions/store.py:106` remains the
  only store implementation — durable invite store is A8 (#2721)'s unlanded
  work.
- `authenticate_external_principal` has **zero** references under
  `packages/*/src`; the seam exists only in the sibling reference app,
  confirming the no-parallel-authority boundary.

## Head-commit vector verification

The five new `refused_submission` cases (missing CSRF, missing identity, wrong
identity, malformed data, interaction retargeting) each repeat the refusal
twice and require the stored invite to stay byte-identical with zero
settlements, then accept exactly one valid response, record exactly the
recipient's payload, and refuse replay without mutating the consumed invite.
All five pass at this SHA against the shipped ASGI app and reference store,
and the four pre-existing requirement failures are unchanged — the additions
broaden positive/negative coverage without weakening any requirement probe.

## AC disposition

- **AC1 — NOT MET.** Local no-account/replay/revocation/race checks pass;
  the four `--runxfail` requirement nodes and the real-PG multi-hop failure
  reproduce exactly as documented. Deployed restart/cross-replica HTTP
  lifecycle **UNVERIFIED**.
- **AC2 — PARTIAL.** Tenant, contact, payload, malicious-shape, scanner-GET
  and refusal-state-safety checks execute locally; provider weak-factor
  enforcement, signing and deployed cancellation **UNVERIFIED**.
- **AC3 — local regression executed.** Core/server HITL 1150 passed /
  4 xfailed / zero skipped; Hive 169 passed; the internal-HITL-reach vector
  is part of the green pack. Hosted CI preservation **UNVERIFIED**.
- **AC4 — PARTIAL.** Exact committed candidate and executable local commands
  published here. Hosted CI, provider-backed deployment and UAT
  **UNVERIFIED**; no such artifacts supplied or generated locally.
- **DoD — NOT MET.** Strict gate refuses certification at this SHA. No test,
  production, gate, ledger or grant changes were made this round; canonical
  `Goal -> Graph -> Run -> NodeRun -> Attempt` remains untouched.

Progress: checked 1 issue; certified 0; skipped 0. Four unmet HTTP/seam
requirement nodes and one real-PG multi-hop requirement node remain unchanged.
Next: material verified-principal/durable canonical integration (A2/A8), then
actual deployment and hosted CI/UAT evidence. Re-running the unchanged
production path cannot lift this hold.
