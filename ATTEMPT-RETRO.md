# ATTEMPT RETRO — lane L2724 (repair round, job 5864b8a9f06044618bbb2bc0cf2e3f30)

## What I tried
- Preserved the in-progress merge state (saved patches under `~/Git/worktrees/incoming-2724-merge-*.patch`), resolved the `ATTEMPT-RETRO.md` conflict against `origin/develop` (`444e6f4a5dc6`), and committed merge `4d525550fe`.
- Diagnosed the exact `check-1.log` failure (`C901 lifespan is too complex (12 > 10)` at `packages/hive-conductor/backend/main.py:213`) plus ran all CI quality ratchets (`check-route-permissions.py`, `check_enumerations.py`, `check-enumerations-provenance.py`, `check-public-routes.py`, `check-vulture-baseline.py`, `check-radon-baseline.py`, `check-reachability.py`, `check-suite-inventory.py`, `check-doc-links.py`).
- Traced `C901` and three other blocking gate failures directly to untested commit `5486024510` (mounting `maistro_server.api.interactions` inside `hive-conductor`), which also failed at runtime (`AuthMiddleware` 401 on `/v1/*`, nonexistent `maistro.graph.durable_runs.interaction.ExternalCanonicalSettlement`, eager `get_oauth_login_service()`, and `oauth_login.VerifiedExternalPrincipal` lacking `.satisfies()`/`.binding`).
- Reverted `5486024510`'s three `packages/hive-conductor/backend/` changes in a clean forward commit (`main.py`, `services/engine.py`, `git rm services/external_principal_verifier.py`), updated `docs/testing/issue-2724-current-attempt.md`, and re-ran the full gate + test + real-PG battery.

## What worked
- Every CI quality gate is now green (RC=0): `ruff check .` (0 errors), `ruff format --check .` (8018 formatted), `check-route-permissions.py` (43 declared, 0 undeclared), `check_enumerations.py` (no new gaps), `check-enumerations-provenance.py` (OK), `check-public-routes.py` (11/11), `check-vulture-baseline.py` (1196=1196), `check-radon-baseline.py` (124=124), `check-reachability.py` (0 violations), `check-suite-inventory.py` (21 suites / 41230 IDs), `check-doc-links.py` (0 broken), `check-external-interaction-certification.py` (ADMISSIBLE 9/9, certified=False).
- Test suites green: certification + vectors `188 passed, 1 xfailed`; 11-file #2724 pack `121 passed, 33 skipped`; real-PG legs on fresh scratch DB `maistro_cert2724_r4` (alembic head `077`, `MAISTRO_REQUIRE_PG_LEGS=1`, dropped after) `33 passed, 0 skipped`; AC3 HITL + invitations `122 passed`; CI/coverage contract `157 passed`.

## What didn't
- Prior commit `5486024510` broke `ruff check .` (`C901 lifespan is too complex (12 > 10)`), `check-route-permissions.py` (`/v1/interactions: NEW undeclared route prefix absent from the trusted base and not previously authorized`), and `check_enumerations.py` (`routes::POST /v1/interactions/external/settle: NEW enumeration gap`) — base-authorized ratchets cannot be bypassed from this branch, and the wiring itself was dead at runtime.
- Issue #2724 closure remains blocked outside this lane: gap (1) (shipped OIDC producer composition) and AC4 (hosted CI at a pinned candidate SHA + deployed Entra/Google UAT) cannot be produced without GitHub mutations, base-authorized route/public-route grants (if hosted in hive-conductor), and a live provider test bed. `exit_ready` stays `false`, `candidate_sha` stays `null`, `claims` stays `{}`.

## What might work next
- Push this branch (via supervisor/human, not worker) and confirm hosted CI runs green on the repaired head (no C901, route-permissions, enumerations, or hive-conductor diff-coverage failures).
- For gap (1), land the A2/A6 OIDC producer composition in a dedicated slice with its own base-authorized grants (or compose an OIDC verifier into `maistro-server` without inverting the substrate->reference-app boundary) and full test coverage.
- Execute deployed Entra/Google UAT, capture hosted CI check-run evidence at the pinned candidate SHA, then flip `exit_ready: true` with a merge commit preserving candidate ancestry.
