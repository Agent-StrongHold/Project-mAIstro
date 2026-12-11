# Attempt retrospective — issue #2724 (lane L2724, branch auto-2724-2724-certify-external-interaction-production)

## What I tried

- Diagnosed the recurring block: every prior round treated `--gate` exit 1 (`certified=False`) as the blocker, but the real, actionable gap inside the lane was ledger gap (1) — the shipped OIDC producer had **no production consumer** (`main.py:848` composed `RefusingExternalPrincipalVerifier` unconditionally).
- Implemented the real Entra/Google verifier at the host seam, per the prior retros' direction and without a `maistro-server` -> hive-conductor dependency:
  - new `packages/maistro-core/src/maistro/interactions/oidc.py` (`OidcExternalPrincipalVerifier`, `OidcProvider`, Entra/Google presets; PyJWT/PyJWKClient, RS* allowlist, exact issuer+audience, `iss/sub/aud/exp` required, amr->STEP_UP, uniform refusal);
  - `Settings.external_oidc_providers` + `ExternalOidcProviderSettings` in `packages/maistro-core/src/maistro/config/settings.py` (fail-closed empty default);
  - `main.py` `_compose_principal_verifier(settings)` composed in lifespan;
  - exports in `maistro.interactions.__init__`.
- Tests (+27, inventory notes written): `packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py` (+21, provider test environment = in-process issuer with RSA keys serving JWKS over real loopback HTTP) and `packages/maistro-server/tests/api/test_external_oidc_door_2724.py` (+6, incl. real-PG leg with the verifier NOT doubled: door -> `PgInteractionInviteStore` -> canonical settlement -> third-pool recovery to COMPLETED).
- Docs: ledger `_comment` + AC1/AC2/DOD notes (exit_ready stays false), round section in `docs/testing/issue-2724-current-attempt.md`.
- Battery: ruff check/format, canonical mypy (1038 files), vulture 1196=1196, radon 124=124 (refactored an interim C(15) `_principal` into 4 helpers instead of seeking a grant), route/enumeration/public-routes/reachability/durable-tables/backlog/doc-links gates, suite inventory with deltas, certification gate default + `--require-admissible` (ADMISSIBLE 9/9), gate+vectors 188/1xfail (boundary still fails under `--runxfail`), core graph/durable_runs 971, server api 823, hive-conductor lifecycle 43, real-PG legs 33 passed on a disposable pg18 container (docker, alembic 077).

## What worked

- The provider test environment (real HTTP JWKS through PyJWKClient) proved the shipped verifier end to end — the evidence class the issue scope names.
- The real-PG door leg converts the strongest prior evidence node's only doubled dependency into executed proof.
- CI runs the certification gate WITHOUT `--gate` (quality.yml:2601), so the honest `exit_ready: false` ledger passes the shipped workflow — earlier rounds' `--gate` exit 1 was a certification-round diagnostic, not the CI wiring.

## What didn't

- Radon flagged my first `_principal` (C, 15) — fixed by refactor, no grant needed.
- `tests/test_external_interaction_production_vectors_2724.py` referenced by a docstring no longer exists at that path; the vectors pack is the root `tests/` file (which does exist and passes).
- The job dir contained no `check-*.log` files despite the prompt citing them; all evidence here was re-executed locally.

## What might work next

- Supervisor/owner: push this branch and confirm hosted CI green at the new head (no route/enumeration/vulture/radon failures expected — all ratchets pass at CI args).
- Operator: run the deployed email -> Entra/Google -> scoped UI -> policy signing -> real-PostgreSQL continuation UAT, then flip `exit_ready`/claims with `candidate_sha` pinned (merge-commit merge to preserve ancestry) and close #2724.
- Optional hardening (recorded divergences, not blockers): URL token carriage on this door vs A4's refuse-URL-carriage door; interaction_invites retention owned by #325.
