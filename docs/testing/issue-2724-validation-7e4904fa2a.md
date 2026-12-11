# #2724 — bounded certification handoff at `7e4904fa2a`

**BLOCKED. This is not production certification or integration approval.**

Tested candidate: `7e4904fa2a944f892634d1979be6b8ed93478d91`.
Job: `e5799f452dc7491d981097b35a5dd80e`. The recording commit changes only
this report and the current-attempt index; it is not the tested SHA.

## Scope and prior-attempt diagnosis

The assigned worktree entered clean. Existing implementation, tests and history
were preserved. The supplied base `47fe63e702418cf271e00f80511f27ace619173c`
resolves and is the merge-base of this candidate; no conflict needs resolution.
The frozen dispatch snapshot completed at 2026-12-10T02:44:47Z. No remote issue,
PR or ref lists were refreshed, and no GitHub mutation was performed.

The previous result and existing reports describe repeated unchanged-head
certification loops, not missing local artifacts. Re-running checks cannot
repair missing production composition or create provider/UAT evidence. This
round therefore records the actual acceptance failures and their evidence limits
rather than adding speculative production fixes or another execution authority.
There were no driver `check-*.log` files on entry. Logs named below were generated
by this writer in the job directory, not supplied by the driver.

## Executed commands

All Python, pytest and Ruff commands below use `uv run` from the worktree root.
PG commands set `MAISTRO_REQUIRE_PG_LEGS=1` and `MAISTRO_TEST_PG_DSN` to the
existing local `maistro_test_2721` database on `127.0.0.1:5434`; Docker confirmed
`maistro-test-2721-pg` is running before execution. No skipped PG leg is counted
as a pass.

| Command | Actual result | Job log |
| --- | --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; exact candidate SHA; ADMISSIBLE, certified=false, 9/9 source surfaces, missing=[] | tool output |
| `python scripts/check-external-interaction-certification.py --gate` | exit 1; refuses certification | `check-certification-gate.log` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | exit 0; 314 passed, 4 xfailed | `check-certification-pack.log` |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=short` | exit 1; 4 failed, 22 passed | `check-production-vectors.log` |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -x -q -rs` | exit 0; 13 passed, 1 xfailed, zero skipped | `check-pg-replicas.log` |
| `pytest packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py --runxfail -q --tb=short` | exit 1; 1 failed, 1 passed | `check-pg-branch-requirement.log` |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | exit 0; 1074 passed, 76 skipped, 4 xfailed | `check-hitl-regression.log` |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | exit 0; 169 passed, 5250 deselected | `check-hive-hitl.log` |
| `ruff check .` and `ruff format --check .` | both exit 0; 7973 files already formatted | `check-ruff.log` |
| `python scripts/check-{suite-inventory,doc-links,merge-markers,backlog-consistency,test-duplicates,contract-markers}.py` (each script separately) | all six exit 0; inventory matches, no duplicate tests or broken links | `check-documentation-gates.log` |
| `git diff --check`; `git diff --numstat 47fe63e702418cf271e00f80511f27ace619173c HEAD -- quality/` | exit 0; no whitespace errors or quality-ledger changes | `check-documentation-gates.log` |

## Actual failures and evidence boundaries

- `api/interactions.py:351-375,387-425` in `packages/maistro-server/src/maistro_server/`
  takes identity directly from `X-External-Identity`. The impersonation probes
  (`tests/test_external_interaction_production_vectors_2724.py:808-861`) first
  reject forged tokens, then reproduce GET **200** and POST **201** with a valid
  forwarded token and copied recipient contact, without provider verification.
  This defeats the forwarded-link fail-safe requirement on this server door.
- `packages/maistro-server/src/maistro_server/main.py:798` configures the
  process-local `InMemoryInteractionInviteStore`. The reconstruction probe
  reproduces an old invite returning **404** while a newly issued invite returns
  **200**. It is store reconstruction, **not** an actual process restart.
- The suspending-store race probe reports **8 settlements for one one-use
  invite**. This uses a store double to expose the check/write window; it is
  **not** proof of a double spend on the shipped non-suspending in-memory store
  or across deployed PG-backed HTTP replicas.
- Real-PG multi-hop requirement fails at
  `packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py:653`:
  `independent-2` and `independent-3` complete only after the human answers.
  The single-hop control passes. This matches the deferred-successor semantics
  documented in `authoritative_fold.py:510-521`, not an infrastructure failure.

The HTTP fixture uses the shipped ASGI app and configures the same reference
construction as startup. It does **not** execute deployment startup, email
transport, federated login, UI, signing or canonical HTTP-to-NodeRun continuation.
These server-door results must not be generalized to every Hive/product door.
The real-PG tests exercise canonical settlement seams, not that missing deployed
chain. Strict xfails remain unmet requirements, never certification coverage.

## AC-by-AC disposition

| Criterion | Executed evidence and remaining gap |
| --- | --- |
| AC1 accountless; independent branches; restart/replay/race; revoked/forwarded safety | Local accountless/replay/revocation controls pass in the vector pack; copied-contact forwarding, reconstruction and suspending-store requirements fail. Real-PG settlement controls pass, multi-hop independence fails. Real deployed restart and cross-replica HTTP lifecycle **UNVERIFIED**. |
| AC2 tenant; weak factor; payload; identity; scanner; malicious input; cancellation | Local tenant/payload/contact/scanner/malicious-input refusals pass; real-PG cancellation seam executes. Contact comparison is not verified identity. Weak-factor/provider and cancellation through a deployed signed-response chain **UNVERIFIED**. |
| AC3 internal HITL | Selected regressions executed: core/server 1074 passed, 76 skipped, 4 xfailed; Hive 169 passed. Skips/xfails are not passes; hosted-CI preservation **UNVERIFIED**. |
| AC4 exact SHA and CI/UAT | Exact tested SHA and commands published above. Hosted CI artifacts, provider environment and UAT **UNVERIFIED**; local logs cannot substitute. |
| DoD merged production path; no parallel authority | **NOT MET**: strict gate exits 1 and real requirements fail. No production behavior, ledger, grant, scheduler, event or authorization authority changed. |

Repository instructions and ADR-059, ADR-120826-b7f4 and accepted
ADR-081226-bb3a were read. The first two are **Proposed**, not accepted authority.
Canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` remains unchanged; this
certification lane does not implement a substitute identity or settlement path.
No tests were added or changed, so no inventory delta is claimed.

**Next:** material verified-principal integration (#2706/#2719), durable
invitation/canonical settlement and multi-hop progress (#2721), then actual
provider-backed deployment, hosted CI and UAT evidence. Do not retry an unchanged
candidate expecting another validation-only commit to clear these holds.

Progress: checked 1 issue; certified 0; skipped issues 0. Known requirement
failures: four HTTP/seam probes and one PG multi-hop case. No new repairable
A10 regression was found in the executed pack.
