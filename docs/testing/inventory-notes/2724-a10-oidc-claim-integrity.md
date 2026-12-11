---
inventory-delta:
  packages/maistro-core/tests: +9
  packages/maistro-server/tests: +2
---
# #2724: signed OIDC claim integrity

Extend the existing real-HTTP JWKS provider-test-environment suites:

- Core: three signed subjects with leading/trailing whitespace remain distinct
  opaque binding keys; six non-boolean `email_verified` claim shapes never
  become verified metadata or satisfy `require_email_verified`.
- Server: two distinct signed subjects cannot reveal or settle the intended
  recipient's invite through the shipped external routes. Both return the
  uniform 404, consume no use, and the legitimate recipient still resolves.

These tests exercise real RSA signatures and the shipped PyJWKClient verifier,
not mocked identity results. They address forwarded-link/wrong-identity and
malformed-claim evidence, not deployed Entra/Google or full lifecycle UAT.
