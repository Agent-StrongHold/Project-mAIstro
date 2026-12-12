# Issue #2724 independent verifier/writer round at d34a5ca4c2

## Frozen scope

- Issue #2724 only; assigned branch/worktree `auto-2724-2724-certify-external-interaction-production`; exact starting HEAD `d34a5ca4c2b9dead1c875426e9da272c98262426` (the prior round's committed docs record), supplied develop base `c1ebe17811a90545f90de14710878cd3246d88a4`.
- Inputs: job `5b5bf484de91487ca98b027076f5a177/dispatch-context.json` (75 sources, complete_for_scope true), existing certification script/ledger, prior validation notes, CI workflow gate definitions. No GitHub mutations; no newly enumerated issues/PRs.
- Starting tree clean; base IS an ancestor (`git merge-base --is-ancestor` exit 0); `git ls-remote origin develop` = `c1ebe17811a9` — **no develop drift, no sync needed**.
- Job directory contains **no `check-*.log` files** (8th consecutive round): driver "deterministic checks" are unavailable, not passing. All evidence below was executed in-lane at this exact SHA.

## Results (all fresh at d34a5ca4c2b9dead1c875426e9da272c98262426)

- `uv run ruff check .`: exit 0, all checks passed. `uv run ruff format --check .`: exit 0, 8045 files already formatted.
- `uv run python scripts/check-suite-inventory.py`: exit 0, 21/21 suites match the recorded inventory (0 byte-identical/redundant test files).
- CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, base `c1ebe17811a9` → candidate `d34a5ca4c2b9`, **1196 reviewed identities → 1196 findings, unclassified 0**. No unbanked identity exists; no `quality/vulture-baseline.json` amendment is warranted (this is not a vulture-lane CI-repair dispatch; no repaired dead code was introduced).
- Certification preflight `uv run python scripts/check-external-interaction-certification.py --require-admissible`: exit 0, **ADMISSIBLE at d34a5ca4c2b9dead1c875426e9da272c98262426: landed=9/9 missing=none**.
- CI's exact workflow step (`.github/workflows/quality.yml:2601`, no arguments): exit 0, same ADMISSIBLE verdict — the hosted A10 gate step would pass at this tree.
- Strict `uv run python scripts/check-external-interaction-certification.py --gate`: **exit 1** — designed fail-closed while the ledger keeps `exit_ready: false`, `candidate_sha: null`, `claims: {}`. An exit-1 strict gate is the gate working as specified, not a regression.
- Certification + vectors: `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q`: **188 passed, 1 xfailed** (the strict xfail documents the in-memory reference store's reconstruction limit; the gate refuses it as coverage, by design).
- AC3 internal HITL regression: `uv run pytest packages/hive-conductor/backend/tests -k "hitl" -q`: **90 passed**.
- Core focused pack: `test_oidc_principal_verifier.py` + `test_external_canonical_settlement_2724.py` + `test_principal_seam_2724.py`: **50 passed**.
- Server focused pack: `test_interaction_invite_store_composition.py` + `test_interactions_gateway_2719.py` + `test_external_oidc_door_2724.py`: **46 passed, 1 skipped** — the skip is the PG leg, explicitly covered unskipped below (a skip is not accepted as evidence).
- Retained PG18 container `maistro-2724-fe241628-pg` restarted (data preserved; port mapping observed `127.0.0.1:55554` — mapping moved again, no data discarded; image env sets `POSTGRES_DB`/`POSTGRES_PASSWORD`, `POSTGRES_USER` unset → image default `postgres`). `MAISTRO_TEST_PG_DSN` + `DATABASE_URL` = `postgresql://postgres:...@127.0.0.1:55554/cert2724`; `uv run alembic current` → **`077 (head)`**; `uv run alembic upgrade head` → exit 0, no-op.
- Required real-PG core pack with `MAISTRO_REQUIRE_PG_LEGS=1`: `test_pg_invite_store.py` + `test_pg_external_settlement_replicas.py` + `test_pg_external_human_branch_requirements_2724.py`: **31 passed, 0 skipped**.
- Required real-PG server pack with `MAISTRO_REQUIRE_PG_LEGS=1`: `test_external_oidc_door_2724.py` (shipped OIDC verifier over real loopback JWKS, durable PG) + `test_pg_external_continuation_2724.py` (shipped HTTP → real-PG canonical continuation/cancellation, third-pool recovery): **10 passed, 0 skipped**. Container stopped afterward; data retained.

## Acceptance disposition

| Criterion | Fresh executed evidence | Remaining limit |
| --- | --- | --- |
| AC1: no account, independent branch progress, restart/replay/race, revoked/forwarded links fail safely | 188+1x vectors; 31 real-PG core tests (one-use races across replicas, restart reconstruction, revocation beats late settlement, both human-branch parameters); 10 real-PG server tests (shipped HTTP continuation, cancellation refusal, third-pool recovery). | Deployed email/provider/browser whole path and actual process restart **UNVERIFIED**; pool reconstruction is not process restart. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Vectors plus shipped OIDC verifier (signature/issuer/audience/expiry/amr) and real-PG cancellation refusal packs pass. | Entra AND Google deployed whole path (delivered email, scoped UI, policy-required signing) **UNVERIFIED**; loopback provider test environment is not those deployments. |
| AC3: preserve internal HITL regression | 90 internal HITL tests pass at the exact SHA. | Proven locally; hosted result at that SHA UNVERIFIED. |
| AC4: publish exact SHA and CI/UAT evidence | Exact tested SHA and itemized local battery published here. | **Hosted CI at a pinned candidate SHA and deployed Entra/Google UAT do not exist** — the lane may not push and has no deployed provider test bed. Owner-side. |
| DOD: merged production path, AC-by-AC evidence, no parallel authority | Preflight ADMISSIBLE 9/9; canonical Goal → Graph → Run → NodeRun → Attempt unchanged; no authority/ledger/grant edits this round. | Merged certified whole path **UNVERIFIED**. |

## Handoff

**BLOCKED on production certification (AC4), not on any reproducible defect.** Every locally executable gate and meaningful test pack re-executed green at the exact candidate-adjacent SHA `d34a5ca4c2`; the strict certification gate is fail-closed exactly as the ledger specifies. No production, test, quality-ledger or grant edits are justified by these checks. No test nodes changed, so no inventory delta note is needed and the inventory gate passes unchanged. The next concrete step is owner-side: an authorized release operator must pin/publish a candidate SHA, obtain hosted CI at that exact SHA, and execute deployed Entra AND Google whole-path UAT (delivered email, scoped UI, policy-required signing, real process restart, security negatives, canonical continuation). Repair actual failures exposed there; keep the certification ledger fail-closed until then. Do not repeat unchanged local-only rounds to manufacture release evidence.

Progress: checked=1 issue, done=1 focused assessment, skipped=0, errors=0 (one env-var correction: alembic needs `DATABASE_URL`, not only `MAISTRO_TEST_PG_DSN`). Worker artifacts: this note, the current-attempt history entry, and `ATTEMPT-RETRO.md`. No push, PR, merge, issue closure or other GitHub mutation.
