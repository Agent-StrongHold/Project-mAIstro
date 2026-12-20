# Issue #2724 focused repair at 4acf92d0f7

## Frozen scope

- Issue #2724 only; assigned branch/worktree; starting HEAD `4acf92d0f7bc61e2792879ecc64057b5f9879b1e`, base `c1ebe17811a90545f90de14710878cd3246d88a4`.
- Inputs: job `bb56ad464f14426ea6ee8f67ddb793e2/dispatch-context.json`, existing certification script/ledger, relevant ADRs and adjacent interaction/HITL tests, exact-debt vulture gate. No GitHub mutations or newly enumerated issues/PRs.
- Planned outputs: this focused validation note and `ATTEMPT-RETRO.md`; production/test/ledger edits only if executed checks establish an actual defect.
- Starting worktree clean (`git diff --stat`, `git status --short`); prior work preserved. History shows earlier rounds already committed substantial implementation and blocked on deployed certification, not lost code. Avoid repeating implementation without a reproduced defect.
- Ambiguity: prompt contains both verifier and writer instructions; explicit assigned repair and mandatory commit interpreted as writer role.
- Job directory snapshot contains no `check-*.log`; driver checks unavailable, not passed.

## Results

- Executed CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1196 reviewed identities -> 1196 findings, unclassified=0. Log: job `worker-vulture.log`. No ledger amendment is warranted: there is no reproduced unbanked identity.
- Read Accepted ADR-081226-9944 (hierarchy), ADR-082826-b601 (canonical consumer), ADR-083026-6c72 (serialized HITL/deadline); ADR-120826-b7f4 remains Proposed. Accepted decisions control; no new execution or authorization authority is permitted.
- Read current certification ledger: `exit_ready: false`, `candidate_sha: null`, `claims: {}`. Do not turn admissibility into production certification.

- `uv run ruff check .`: exit 0; `uv run ruff format --check .`: exit 0 (8045 files). `uv run python scripts/check-suite-inventory.py`: exit 0 (21 suites, 41339 unique identities). Logs: job `worker-{ruff,format,inventory}.log`.
- Certification `--require-admissible`: exit 0, ADMISSIBLE 9/9 at the exact starting SHA; strict `--gate`: exit 1, same ADMISSIBLE verdict, not CERTIFIED. Logs: job `worker-{admissible,certification-gate}.log`. Neither proves provider/UAT certification.
- Production reachability inspected: server lifespan `main.py:857-868` composes gateway over canonical graph store and configured principal verifier; `canonical_settlement.py:121` forwards through `settle_interaction`. Local OIDC door tests mount shipped router with ASGI and loopback JWKS issuer; PG continuation reconstructs pools, explicitly not processes. These are meaningful integration tests, not deployed Entra/Google email/UI/signing UAT.

- Fresh scoped tests (`uv run pytest <explicit existing paths> -x -q`): core OIDC verifier + canonical settlement + principal seam **50 passed**; server composition + gateway + real OIDC door **46 passed, 1 skipped** (PG DSN unset); internal HITL timeout/cancel + authorization + door + durable approval + invitation lifecycle **107 passed**. Logs: job `worker-tests-{core,server,hitl}.log`. Deprecation warnings only. The skipped PG leg is not accepted as evidence and will be run explicitly against retained PG.
- Confirmed retained container `maistro-2724-fe241628-pg` exists, stopped, image `pgvector/pgvector:pg18`; will reuse its data rather than discard it.

- Initial PG wrapper exited 1 with `KeyError: 'POSTGRES_USER'` before any DB/test command: the retained official PG image sets POSTGRES_DB and POSTGRES_PASSWORD but leaves POSTGRES_USER unset (image default is `postgres`). Container was stopped in `finally`, data preserved. This is a validation-wrapper error, not product evidence; retry uses the documented image default.

- Retried against retained PG18 on observed loopback port 55553: `uv run alembic current` -> `077 (head)`; `uv run alembic upgrade head` -> exit 0, no-op. With `MAISTRO_REQUIRE_PG_LEGS=1`, plain asyncpg DSN and SQLAlchemy URL configured: core invite-store + cross-replica settlement + human-branch requirements **31 passed, 0 skipped**; server real-OIDC door + HTTP canonical continuation/cancellation **10 passed, 0 skipped**. Logs: job `worker-pg-{current,upgrade,core,server}.log`. Container stopped; data preserved. The earlier non-PG server skip is now explicitly covered.

- `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q`: **188 passed, 1 xfailed**, exit 0. Log: job `worker-vectors.log`. Expected failure describes the in-memory reference store's reconstruction limit; it is not production restart coverage.
- Frozen dispatch check records contain **0 checks at the exact starting SHA**. Supplied linked-PR check SHAs are `edc51a737c2f`, `fc8b692a5743`, `512008883bf4`, `3296e2e9d88c`, not this tested tree. No live GitHub query/mutation. Exact-SHA hosted CI remains UNVERIFIED, not inferred from passing local gates.

## Acceptance disposition

| Criterion | Fresh executed evidence | Remaining limit |
| --- | --- | --- |
| AC1: no account, branch progress, restart/replay/race, revoked/forwarded links | 188+1x vectors, 31 real-PG core and 10 real-PG server tests; no-account access, independently progressing human branches, reconstructed pools, one-use races/refusals and canonical continuation. | Deployed email/provider/browser lifecycle and actual process restart **UNVERIFIED**; pool reconstruction is not process restart. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Vectors plus real OIDC verifier/door and PG HTTP cancellation packs pass. | Entra AND Google, scoped UI, policy-required exact-payload signing as a deployed whole path **UNVERIFIED**; loopback issuer is not those deployments. |
| AC3: preserve internal HITL | 107 internal HITL/invitation regression tests pass at the exact starting SHA. | Proven locally; hosted result at that SHA UNVERIFIED. |
| AC4: publish exact SHA and CI/UAT | Exact tested SHA and local command results published in this note. | Hosted CI and deployed/UAT evidence at a pinned candidate **UNVERIFIED**. |
| DOD: merged production path, AC evidence, no parallel authority | Canonical adapter/source and meaningful integration tests inspected; no authority changes this round. | Merged certified whole path **UNVERIFIED**. |

## Exact scoped pytest commands

All below use `uv run pytest`, the listed paths in order, followed by `-x -q`:

- Core (50 passed): `packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py`.
- Server (46 passed, 1 PG skip subsequently covered): `packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py`.
- HITL (107 passed): `packages/hive-conductor/backend/tests/test_hitl_timeout_cancel.py packages/hive-conductor/backend/tests/test_hitl_authorization_service.py packages/hive-conductor/backend/tests/test_hitl_door.py packages/hive-conductor/backend/tests/test_hitl_durable_approval.py packages/hive-conductor/backend/tests/test_interaction_invitation_lifecycle.py`.
- Required PG core (31 passed): `packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py`.
- Required PG server (10 passed): `packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py`.

## Handoff

**BLOCKED** on production certification, not reproduced scanner debt. No production, test, quality-ledger or grant edits are justified by these checks. No test nodes changed, so no inventory delta note is needed; inventory gate passes unchanged. An authorized release operator must pin/publish a candidate, obtain hosted CI at that SHA and execute deployed Entra AND Google whole-path UAT (delivered email, scoped UI, required signing, real process restart, security negatives and canonical continuation). Repair actual failures exposed there; keep the certification ledger fail-closed until then. Do not repeat unchanged local-only repair rounds to manufacture release evidence.

Progress: checked=1 issue, done=1 focused assessment, skipped=0 issues, errors=1 corrected PG wrapper error; next=authorized exact-SHA hosted CI/UAT. This note and the retrospective are the only tree changes; worker logs reside in the assigned job directory (not driver `check-*.log`). No push, PR, merge, issue closure or other GitHub mutation.
