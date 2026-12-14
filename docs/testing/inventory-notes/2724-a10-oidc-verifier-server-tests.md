---
inventory-delta:
  packages/maistro-server/tests: +6
---
# 2724 A10: shipped-server OIDC door composition coverage

Adds `packages/maistro-server/tests/api/test_external_oidc_door_2724.py`
(+6 in `packages/maistro-server/tests`) for the composition the certification
ledger recorded as the remaining wiring gap.

## Why

`maistro_server.main` composed `RefusingExternalPrincipalVerifier`
unconditionally, so no deployment could put a real OIDC-verified non-member
credential through the shipped external door. The repair composes
`maistro.interactions.oidc.OidcExternalPrincipalVerifier` when
`Settings.external_oidc_providers` names issuers (refusing verifier otherwise,
unchanged), and these nodes pin both sides of that seam:

- **startup composition**: unconfigured keeps the refusing verifier (fail
  closed, unchanged posture); configured composes the shipped verifier, and
  the Google preset resolves to the documented issuer;
- **shipped routes with real verification**: an ID token minted by a provider
  test environment (in-process issuer, real loopback HTTP JWKS) reveals and
  settles through the shipped `/v1/interactions/external/*` routes; a valid
  token bound to another subject answers the uniform 404 (wrong_identity
  non-oracle) and a tampered token the uniform 401;
- **deployment assurance floor with real evidence**: a verified single-factor
  token (`amr=["pwd"]`) is refused 401 under a composed `STEP_UP` floor while
  a real step-up token resolves — the weak-factor vector executed against
  genuine OIDC claims rather than a verifier double;
- **real PostgreSQL continuation** (`MAISTRO_TEST_PG_DSN`, skipped without
  it): the real token settles through the durable `PgInteractionInviteStore`
  and the canonical settlement continuation across pool reconstruction, and a
  third independently pooled reader resumes the same canonical Run to
  COMPLETED. The verifier in this leg is not a double.

## What this does not claim

The PG leg reconstructs pools rather than processes, and the provider test
environment is not a deployed Entra/Google UAT; hosted CI at a pinned
candidate SHA and deployed-provider UAT remain AC4 blockers. The ledger's
`exit_ready` stays false and claims stay empty.
