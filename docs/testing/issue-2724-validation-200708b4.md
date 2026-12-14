# Issue #2724 — bounded validation at develop-synced head

**BLOCKED: not production certification.** Tested candidate:
`200708b4510635a6e04dbf87c7ce091f18252c45` (origin/develop `0d811a2355` merged;
base per lane brief `0d811a2355ebe9a075f037bac32638f1e70417db`).
Job: `8f88da1012ef428abe7b6d34f6e4bc25`.

## Scope and decision

Snapshot: issue #2724 only. Starting state was an **unresolved in-progress
develop-sync merge** left by a rate-limited prior attempt: MERGE_HEAD
`5fe850ae09` (#2894), conflicted `ATTEMPT-RETRO.md`, staged
`docs/planning/epic-2888-slices.{md,json}`. Salvaged, not restarted: both
conflicts resolved preserving every side (L2724 retro primary, #2888 and L2886
lane retros as labeled historical appendices, full text), sync completed to
`origin/develop` `0d811a2355`. `git diff --numstat origin/develop -- quality/`
shows only the pre-existing branch-side `durable-table-retention.json` delta
(24 rows added by this branch's own prior rounds; the merge itself introduced
**zero** ledger rows, verified `git diff dc22f00ec1..200708b451 -- quality/` is
empty). No runtime, grant or ledger edits. No tests added: no inventory delta.

The supplied job directory contains **no `check-*.log`**: driver verification
is unavailable and not assumed green. Latest issue comments (captured
2026-12-14T18:27Z) contain no new owner CI/UAT evidence.

## Executed commands

All Python commands use `uv run`; pytest uses `-q`. Fresh worktree venv ensured
with `uv sync --locked --extra dev`.

| Command / suite | Actual outcome |
| --- | --- |
| `ruff check .` | exit 0, All checks passed! |
| `ruff format --check .` | exit 0, 8137 files already formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; 1195 reviewed identities = 1195 findings (base `0d811a2355eb` vs candidate `200708b45106`) |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; ADMISSIBLE, landed 9/9, missing=[], certified=false |
| Same script `--gate` | exit 1, intended refusal while claims remain empty |
| Focused pack below | **305 passed, 1 xfailed** (57.36s) |
| Real-PG pack below | **47 passed**, no skips/xfails (49.08s) |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction'` | **169 passed**, 5381 deselected (19.73s) |
| `python scripts/check-suite-inventory.py` | exit 0; all 21 suites match (develop's +4 approval-refusal tests already recorded) |
| `python scripts/check-doc-links.py` | exit 0; every relative link resolves |
| `git diff --check` | exit 0 |

Focused pack paths (prior round's 301-pack plus develop's new guard tests):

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
(`maistro-2724-sync-pg`, port 55561, database `cert2724_200708`) migrated
`alembic upgrade head` from zero → **`077`** (the A10 #2724 migration), an
improvement over prior rounds' reused databases. `MAISTRO_TEST_PG_DSN`,
`DATABASE_URL` and `MAISTRO_REQUIRE_PG_LEGS=1` made unavailable PG fail
loudly. Credentials stayed in the subprocess environment, never printed or
committed. The OIDC issuer is the local RSA/JWKS provider test environment;
no deployed Entra/Google, email delivery or browser UAT is claimed. The xfail
remains the in-memory reference-store reconstruction boundary; durable restart
is exercised in the real-PG pack including actual process kill/restart.

## Acceptance disposition

| Criterion | Evidence and limit |
| --- | --- |
| AC1 no account, independent progress, restart/replay/race, revoked/forwarded links | Focused vectors and 47 real-PG tests pass at `200708b45106`, including canonical continuation and process restart. Deployed email/provider lifecycle remains UNVERIFIED. |
| AC2 cross-tenant, weak factor, changed payload, wrong identity, scanner GET, malicious input, cancellation | Focused adversarial vectors, real OIDC verifier and real-PG cancellation/refusal tests pass. Deployed Entra AND Google UAT remains UNVERIFIED. |
| AC3 internal HITL regression | Core durable approval/fail-closed tests pass in the 305-pack; 169 hive HITL/interaction nodes pass — preserved. |
| AC4 exact SHA and CI/UAT | Exact tested SHA published above. Hosted CI and deployed email → Entra AND Google → scoped UI → exact-effect signing UAT at that SHA remain UNVERIFIED; no owner evidence in dispatch. |
| DoD merged production path | UNVERIFIED; local preflight (ADMISSIBLE 9/9) is not whole-path deployment certification. Canonical execution authority untouched. |

Owner re-entry requirement unchanged: supply green hosted CI and
positive/negative deployed lifecycle UAT pinned to a candidate SHA, then run
the strict certification gate against truthful claims. This lane cannot push
or manufacture owner artifacts.

Progress: checked 1, done 0 certified (bounded validation complete), skipped 0,
unexpected errors 0; next: owner artifacts, not speculative local repair.
