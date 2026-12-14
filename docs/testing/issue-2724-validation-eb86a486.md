# Issue #2724 — bounded exact-debt repair validation

**BLOCKED: not production certification.** Tested candidate:
`eb86a4865869088d9f06162171b2795b83f2824e`, base
`c8580af36f82d78cbc152863e49daeb70638d924`.
Job: `5402dddd86d74337b98d800c734af45b`.

## Scope and decision

Snapshot: issue #2724 only; preserve existing implementation. Starting tree
clean. No driver `check-*.log` exists in the supplied job directory, so no
driver success or failure is assumed. Prior rounds stalled on unavailable
owner artifacts; this round first tested the explicit exact-debt repair premise.
The CI-exact vulture scan **passes**, so no ledger amendment or speculative
code deletion is justified. No runtime, test, grant or ledger changes made.
No tests added: no inventory delta required.

Read repository instructions, accepted ADR-083026-6c72 (canonical HITL
settlement/deadline authority), and proposed ADR-120826-b7f4 (interaction
projection). Inspected canonical settlement forwarding and the OIDC provider
fixture. Proposed guidance is not treated as accepted authority; no competing
scheduler, authorization path or execution store is introduced.

## Executed commands

All Python commands use `uv run`; pytest uses `-x -q`.

| Command / suite | Actual outcome |
| --- | --- |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; 1195 reviewed identities = 1195 findings; unclassified 0; never_allowlist 0 |
| `ruff check .` | exit 0, All checks passed! |
| `ruff format --check .` | exit 0, 8125 files already formatted |
| `python scripts/check-external-interaction-certification.py --json` | exit 0, ADMISSIBLE, landed 9/9, certified=false, missing=[] |
| Same script `--gate` | exit 1, intentionally refuses certification while claims remain empty |
| Focused pack below | 301 passed, 1 xfailed (58.38s) |
| Real-PG pack below | 47 passed, no skips or xfails (48.80s) |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction'` | 169 passed, 5381 deselected (23.97s) |
| `python scripts/check-suite-inventory.py` | exit 0; all 21 suites match |
| `python scripts/check-doc-links.py` | exit 0; 0 broken links |
| `git diff --check` | exit 0 |

Focused pack paths:

- `tests/test_external_interaction_certification.py`
- `tests/test_external_interaction_production_vectors_2724.py`
- `packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py`
- `packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py`
- `packages/maistro-server/tests/api/test_interactions_gateway_2719.py`
- `packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py`
- `packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py`

The expected xfail is the in-memory reference-store reconstruction boundary,
not evidence of durable production restart. Durable restart is exercised in
the separate real-PG pack, including actual process kill/restart.

Real-PG pack paths:

- `packages/maistro-core/tests/interactions/test_pg_invite_store.py`
- `packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`
- `packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py`
- `packages/maistro-server/tests/api/test_external_oidc_door_2724.py`
- `packages/maistro-server/tests/api/test_pg_external_continuation_2724.py`
- `packages/maistro-server/tests/api/test_process_restart_2724.py`
- `packages/maistro-server/tests/api/test_interaction_invite_store_composition.py`

Used the resolved, running container `maistro-2724-fe241628-pg` on port 55560,
existing database `cert2724_c7d49`. Direct SQL verified alembic version `077`
before tests. `MAISTRO_TEST_PG_DSN` and `DATABASE_URL` named that database;
`MAISTRO_REQUIRE_PG_LEGS=1` made unavailable PG fail loudly. Credentials were
read into the subprocess environment from local Docker configuration, not
printed or committed. This was a reused migrated database, not a fresh migration
validation. The OIDC issuer is a local RSA/JWKS provider test environment,
not deployed Entra/Google; no email delivery or browser UAT is claimed.

## Acceptance disposition

| Criterion | Evidence and limit |
| --- | --- |
| AC1 no account, independent progress, restart/replay/race, revoked/forwarded links | Focused vectors and 47 real-PG nodes pass, including canonical continuation and process restart. Deployed email/provider lifecycle remains UNVERIFIED. |
| AC2 cross-tenant, weak factor, changed payload, wrong identity, scanner GET, malicious input, cancellation | Focused adversarial vectors, real OIDC verifier and real-PG cancellation/refusal tests pass. Deployed Entra AND Google UAT remains UNVERIFIED. |
| AC3 internal HITL regression | Core durable approval/fail-closed tests in 301-pack and 169 hive HITL/interaction nodes pass. |
| AC4 exact SHA and CI/UAT | Exact tested SHA published above. Hosted CI and deployed email → Entra AND Google → scoped UI → exact-effect signing UAT at that SHA remain UNVERIFIED. |
| DoD merged production path | UNVERIFIED; local preflight is not whole-path deployment certification. Canonical execution authority untouched. |

Owner re-entry requirement: supply green hosted CI and positive/negative
deployed lifecycle UAT pinned to a candidate SHA. Then validate claims with the
strict certification gate. This lane cannot push or manufacture owner artifacts.
The prior stale retention-prose finding remains outside the explicit vulture
ledger exception; no quality ledger has been edited.

Progress: checked 1, done 0 certified (bounded validation complete), skipped 0,
unexpected errors 0; next: owner artifacts, not speculative local repair.
