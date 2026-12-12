# Issue #2724: bounded repair assessment at 2f555c98d8

## Frozen scope

- One item: issue #2724, branch `auto-2724-2724-certify-external-interaction-production`, starting SHA `2f555c98d84909b8196d78ba94b88aec98ccdef3`; supplied base `c1ebe17811a90545f90de14710878cd3246d88a4`.
- Evidence snapshot: `/home/dev/maistro/jobs/8e07162c0e6e4110a001b405bcaa03bb/dispatch-context.json`. No GitHub enumeration or mutations.
- Inspect existing interaction/OIDC composition, canonical settlement, their adjacent tests, certification checker/evidence, accepted interaction/runtime ADRs, and the vulture/promotion CI gates. Modify only demonstrated defects, this report, and `ATTEMPT-RETRO.md`; add an inventory note if tests change.
- Initial `git log --oneline -20`, `git diff --stat`, `git status --short`: prior implementation and promotion-boundary repair preserved; clean tree. No incoming changes to salvage.
- Current job directory contains no `check-*.log`: not found; skipped. Prior result `4b3c1d52e5304979885d48e57c77855b/result.json` reports BLOCKED, not approval.

## Approach and ambiguity

The repair dispatch names vulture debt but supplies no current failing identity. Run the exact CI scan before considering ledger changes. Earlier attempts suffered provider quota errors or the production certification prerequisite; repeating broad speculative repairs cannot supply hosted CI or live provider UAT. Preserve the last real fix and independently test it. Local tests are not deployed certification. This is the writer repair role; no push, merge, or live-owner actions are authorized.

## Results

- Exact CI vulture scan: PASS, 1196 reviewed identities / 1196 findings, `unclassified: 0`, `never_allowlist: 0`. No unbanked identities exist; no ledger amendment is justified.
- `uv run python scripts/check-promotion-surface.py`: PASS (`promotion surface: ok`); the prior repair remains intact.
- `uv run ruff check .`: PASS. `uv run ruff format --check .`: PASS (8037 files).
- `uv run python scripts/check-suite-inventory.py`: PASS, 21 suites / 41291 distinct nodes, no duplicates. No tests added this round; no inventory delta.
- Supplied base and head both resolve locally. The vulture gate reports its actual comparison base as `e8bc35e64679`; this is not a hosted CI result at the supplied develop base.

- Core OIDC, principal seam, canonical forwarding tests: 50 passed (`uv run pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py -x -q`).
- Server composition and gateway tests: 39 passed (`uv run pytest packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q`).
- Real PG18: reused the prior lane's stopped container `maistro-2724-fe241628-pg`, resolved its dynamic loopback port, confirmed `uv run alembic current` = `077 (head)` and ran `uv run alembic upgrade head`. No database or container data discarded. With `MAISTRO_TEST_PG_DSN`, `MAISTRO_TEST_DATABASE_URL`, `DATABASE_URL` set to that database and `MAISTRO_REQUIRE_PG_LEGS=1`:
  - `uv run pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -x -q`: 31 passed, zero skipped.
  - `uv run pytest packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py -x -q`: 10 passed, zero skipped.
  - Stopped the container afterward using an EXIT trap; retained all data.
- `uv run python scripts/check-external-interaction-certification.py --json`: exit 0, `ADMISSIBLE`, 9/9 surfaces, `certified: false`. Local output `/tmp/2724-8e07162-preflight.json`.
- `uv run python scripts/check-external-interaction-certification.py --gate`: exit 1, `ADMISSIBLE (admissible=True, certified=False)`. Local output `/tmp/2724-8e07162-certification-gate.log`. This is the actual unmet certification gate, not vulture debt. Evidence ledger remains unchanged (`exit_ready: false`, `candidate_sha: null`, `claims: {}`).

- `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q`: 188 passed, 1 xfailed. The strict expected failure at `tests/test_external_interaction_production_vectors_2724.py:907` constructs the in-memory reference store; it is NOT restart certification. Durable restart coverage is the independently executed PG pack above.
- `uv run pytest packages/hive-conductor/backend/tests -k hitl -x -q`: 90 passed, 5329 deselected, zero skipped.
- Total focused test results: 408 passed, 1 xfailed. Dependency deprecation warnings only; no test failures.
- Read supplied historical `/home/dev/maistro/jobs/a4641f06211b470f9a4c360004bd6e03/check-1.log`: `C901 lifespan is too complex (12 > 10)` at `packages/hive-conductor/backend/main.py:213`. Current full-tree ruff passes; this historical defect does not reproduce. No cosmetic repair or invented scanner identity is warranted.

## Architecture reconciliation

The interaction ADR `ADR-120826-b7f4` is Proposed, not Accepted; use it as contract context only. Accepted `ADR-081426-1f7c` and `ADR-081226-69ee` preserve canonical Graph/Run/NodeRun/Attempt ownership and separate runtime mechanics from domain authority. Inspection of `packages/maistro-core/src/maistro/interactions/canonical_settlement.py:121` confirms forwarding via `settle_interaction` to the existing durable store, not a new scheduler. `packages/maistro-server/src/maistro_server/main.py:862` composes that gateway with the Container's graph run store, and line 873 composes the verifier. No conflicting execution model or scope expansion is needed; no runtime code changed this round.

## Acceptance evidence and limits

All local executions tested runtime code at exact SHA `2f555c98d84909b8196d78ba94b88aec98ccdef3`; this report/retrospective commit changes documentation only.

| Criterion | Executed evidence | Remaining limit |
| --- | --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | Vectors `TestAC1NoAccountRequired`, `TestAC1RaceBoundary`, `TestUnverifiedContactBoundary`; real-PG `test_pg_invite_store.py` reconstruction/race/revocation tests; both parameters of `test_external_human_independent_branch_progress_survives_peer_settlement`; HTTP/PG continuation and real RSA/JWKS OIDC tests above | Pool/store reconstruction is not a deployed process restart. Actual delivered email and both deployed provider flows remain UNVERIFIED. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Vectors `TestAC2AdversarialMatrix` and `TestAC2WeakFactorBoundary` execute positive controls plus refusals; OIDC door verifies real signed claims from a loopback issuer; real-PG continuation `[cancel]` and settlement replicas cover canonical cancellation/refusal | Local issuer is not Entra or Google UAT. No deployed scoped UI or policy-required exact-payload signing evidence; whole-path certification UNVERIFIED. |
| AC3: preserve internal HITL | 90 passed in hive-conductor `-k hitl`, plus `TestAC3InternalHitlBoundary` in the passing vectors pack | VERIFIED for the focused local regression scope, not a claim that every package's suite ran. |
| AC4: publish exact SHA and CI/UAT | Exact tested SHA and commands recorded here; preflight sees all 9 surfaces | Hosted CI at this candidate and deployed Entra AND Google UAT remain UNVERIFIED; no current driver logs supplied. Prior remote check results at different SHAs cannot prove this candidate. |
| DOD: merged production path, executable tests, canonical authority | Production composition helpers and canonical store exercised, including 41 real-PG passes with zero skips | Merge/integration and whole-path production certification UNVERIFIED. No GitHub mutations authorized or performed. |

## Disposition and next action

**BLOCKED**, not merge-ready. The named vulture repair has no current defect to amend; the actual unresolved command is the strict certification gate. Keep the evidence ledger fail-closed. The prior OIDC/promotion-boundary repair is preserved and independently validated. No source, tests, grants, or quality ledgers changed; no inventory note required.

An authorized release operator must obtain hosted CI at a pinned candidate and execute/publish deployed email -> Entra AND Google verification -> scoped UI -> policy-required exact-payload signing -> canonical settlement -> real Run continuation, including restart, replay/race, revocation/forwarding, adversarial refusals and cancellation. Repair only failures observed there. Record authentic evidence before setting `exit_ready`/claims and requiring `--gate` to pass. This lane cannot replace those actions with local fixtures or a ledger flip.

Existing recorded URL-token carriage and undecided invite-retention risks remain unchanged (see certification ledger DOD note); local passes do not resolve them. Progress: checked=1 issue, done=1 focused assessment, skipped=0 issues, errors=0 validation defects reproduced (strict certification intentionally remains blocked); next=owner-hosted CI/UAT evidence.
