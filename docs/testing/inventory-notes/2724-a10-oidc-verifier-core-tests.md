---
inventory-delta:
  packages/maistro-core/tests: +21
---
# 2724 A10: shipped OIDC verifier provider-test-environment coverage

Adds `packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py`
(+21 in `packages/maistro-core/tests`) alongside the new production consumer
`packages/maistro-core/src/maistro/interactions/oidc.py`.

## Why

The #2724 certification ledger's last wiring gap was that A2's OIDC producer
had no shipped production consumer: startup composed
`RefusingExternalPrincipalVerifier` unconditionally, so a real OIDC-verified
non-member credential could never reach the external door. The repair lands
`OidcExternalPrincipalVerifier` (PyJWT + PyJWKClient, the same machinery the
internal auth door `maistro.security.auth_jwt.JWTAuthProvider` ships) with
Entra/Google issuer presets and an explicit-contract escape hatch, config
composability (`ExternalOidcProviderSettings`), and the tests that prove the
crypto contract instead of asserting it:

- a **provider test environment** — an in-process OIDC issuer holding RSA
  keys and serving its JWKS over real loopback HTTP — drives the verifier
  through PyJWKClient's actual fetch path (kid lookup, caching), per the
  evidence class the issue scope names;
- a correctly minted token vouches exactly the principal it names: binding on
  `(provider, sub)`, email as contact metadata only, `amr` step-up mapping to
  `STEP_UP`;
- adversarial credentials (unknown key, wrong audience, wrong issuer, expired,
  `alg=none`, tampered, missing/oversized subject, unverified email under a
  `require_email_verified` policy) are all refused with the **same** uniform
  signal, asserted as a set so a failure detail can never become an oracle;
- configuration fails closed before any token is verified: non-loopback
  plain-HTTP issuers refused, empty provider lists refused, URL-structure
  injection in tenant ids refused.

## What this does not claim

Provider test environments stand in for Entra ID/Google with the same RS256 +
JWKS contract; deployed-provider UAT and hosted CI at a pinned candidate SHA
remain AC4 prerequisites owned outside the lane. The ledger's `exit_ready`
stays false and claims stay empty.
