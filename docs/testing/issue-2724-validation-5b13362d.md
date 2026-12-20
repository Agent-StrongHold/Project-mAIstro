# Issue #2724 validation — head `5b13362dee6d`

Repair round for the interrupted develop-sync merge (previous block: mid-merge
`ATTEMPT-RETRO.md` conflict, MERGE_HEAD `09ad85d61e`). Salvage-first: the merge
was completed, not restarted — `5b13362dee` = `5dd8b4e45c` (this lane's prior
battery) + `09ad85d61e` (develop's #2889 decomposition, 1 commit).

Merge safety, verified not assumed:

- `git diff 0d811a2355..09ad85d61e -- quality/` is **empty**: develop added no
  quality-ledger rows since the merge base, so the branch-side 24-row
  `durable-table-retention.json` delta (this lane's own alembic-077 invite rows)
  survives the merge intact. Post-merge `git diff --numstat 09ad85d61e HEAD -- quality/`
  = exactly those 24 added rows, nothing lost.
- Develop brings one commit: the #2889 scoped slice plan
  (`docs/planning/epic-2889-slices.{md,json}`) plus its lane retro. Conflict in
  `ATTEMPT-RETRO.md` resolved per house pattern (L2724 retro primary, #2889 retro
  appended as a labeled full-text appendix).

All Python commands use `uv run`; pytest uses `-q`. No tests added this round;
inventory unchanged (no `inventory-notes` delta required — suite inventory still
matches).

| Command / suite | Actual outcome |
| --- | --- |
| `ruff check .` | exit 0, All checks passed! |
| `ruff format --check .` | exit 0, 8139 files already formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; 1195 reviewed identities = 1195 findings (base `09ad85d61ee5` vs candidate `5b13362dee6d`), never_allowlist 0 |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; ADMISSIBLE, landed 9/9, missing=[], certified=false |
| Same script `--gate` | exit 1, intended refusal while owner claims remain empty |
| Focused pack below | **305 passed, 1 xfailed** (61.51s) — identical to the `200708b45106` battery |
| Real-PG pack below | **47 passed**, no skips/xfails (48.15s) |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction'` | **169 passed**, 5381 deselected (28.31s) |
| `python scripts/check-suite-inventory.py` | exit 0; all 21 suites match; 0 duplicate identities; 0 byte-identical files |
| `python scripts/check-doc-links.py` | exit 0; every relative link resolves |
| `git diff --check` | exit 0 |

Focused pack paths (identical to `issue-2724-validation-200708b4.md`):

- `tests/test_external_interaction_certification.py`
- `tests/test_external_interaction_production_vectors_2724.py`
- `packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py`
- `packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py`
- `packages/maistro-server/tests/api/test_interactions_gateway_2719.py`
- `packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py`
- `packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py`
- `packages/maistro-core/tests/capabilities/test_unattended_effect_approval_refusal.py`

Real-PG pack paths (identical to `issue-2724-validation-eb86a486.md`):

- `packages/maistro-core/tests/interactions/test_pg_invite_store.py`
- `packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`
- `packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py`
- `packages/maistro-server/tests/api/test_external_oidc_door_2724.py`
- `packages/maistro-server/tests/api/test_pg_external_continuation_2724.py`
- `packages/maistro-server/tests/api/test_process_restart_2724.py`
- `packages/maistro-server/tests/api/test_interaction_invite_store_composition.py`

Real-PG legs ran against a **fresh** pgvector/pg18 container
(`maistro-2724-5b1336-pg`, port 55562, database `cert2724_5b1336`) migrated
`alembic upgrade head` from zero → **`077`** (the A10 #2724 migration), with
`MAISTRO_REQUIRE_PG_LEGS=1` making unavailable PG fail loudly. Credentials stayed
in the subprocess environment, never printed or committed. The OIDC issuer is the
local RSA/JWKS provider test environment; no deployed Entra/Google, email
delivery or browser UAT is claimed. The xfail remains the in-memory
reference-store reconstruction boundary; durable restart is exercised in the
real-PG pack including actual process kill/restart.

## Acceptance disposition

| Criterion | Evidence and limit |
| --- | --- |
| AC1 no account, independent progress, restart/replay/race, revoked/forwarded links | Focused vectors and 47 real-PG tests pass at `5b13362dee6d`, including canonical continuation and process restart. Deployed email/provider lifecycle remains UNVERIFIED. |
| AC2 cross-tenant, weak factor, changed payload, wrong identity, scanner GET, malicious input, cancellation | Focused adversarial vectors, real OIDC verifier and real-PG cancellation/refusal tests pass. Deployed Entra AND Google UAT remains UNVERIFIED. |
| AC3 internal HITL regression | Core durable approval/fail-closed tests pass in the 305-pack; 169 hive HITL/interaction nodes pass — preserved. |
| AC4 exact SHA and CI/UAT | Exact tested SHA published above. Hosted CI and deployed email → Entra AND Google → scoped UI → exact-effect signing UAT at that SHA remain UNVERIFIED; no owner evidence in dispatch (checked comments through capture 2026-12-14T21:57Z — only prior attempt retros and progress markers). |
| DoD merged production path | UNVERIFIED; local preflight (ADMISSIBLE 9/9) is not whole-path deployment certification. Canonical execution authority untouched. |

Owner re-entry requirement unchanged: supply green hosted CI and
positive/negative deployed lifecycle UAT pinned to a candidate SHA, then run
the strict certification gate against truthful claims. This lane cannot push
or manufacture owner artifacts.

Progress: checked 1, done 0 certified (bounded validation complete), skipped 0,
unexpected errors 0; next: owner artifacts, not speculative local repair.
