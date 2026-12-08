---
inventory-delta:
  packages/maistro-core/tests: +16
  packages/hive-conductor/backend/tests: +9
---

# #2706 Google issuer admission in the cryptographic verification path

Repair round for the Codex review finding on PR #2742 (`google.py:150`) and the
coverage-gate red at head `f2bab81468`: Google signs real id_tokens under both
documented issuer spellings (`https://accounts.google.com` and
`accounts.google.com`), but the production `JWKSIdTokenVerifier` enforced exact
equality against the canonical form only, so a token carrying the bare-host
`iss` — an issuer the module itself declared admitted — was rejected by the
cryptographic path before `GoogleIdentityKey.from_claims()` could canonicalize
it.

The fix admits documented alternate spellings generically:
`OAuthProviderConfig.extra_issuers` widens PyJWT's issuer admission (a
`Container[str]`) and the shared claim check to exactly
`issuer + extra_issuers`; `build_google_provider_config()` passes the bare-host
form. Every admitted form is signature-verified; anything else still fails
closed. `issuer` remains the canonical form identities normalize to, so the
durable `iss|sub` key is identical under both spellings. Empty `extra_issuers`
keeps every existing provider's behavior byte-for-byte unchanged.

## Why the counts moved

`packages/maistro-core/tests` (+16):

- `tests/auth/test_oauth.py` (+3): an alias issuer is admitted through the real
  JWKS delegate; without `extra_issuers` the alias is still rejected; issuers
  outside `issuer + aliases` (including near-misses of the alias) fail closed.
- `tests/auth/test_google.py` (+13): the builder admits exactly the two
  documented issuer forms; a non-string `iss` fails closed in the public
  normalizer; builder hosted-domain validation (valid, and empty/blank/space/
  slash/at-sign refusals); verifier refuses a blank hosted domain; a real
  RS256 token with the bare-host issuer passes the production cryptographic
  path and normalizes to the canonical `iss|sub` key identical to the
  canonical spelling's; issuer forgery (suffix, scheme-downgrade, prefix) is
  rejected in the cryptographic path.

`packages/hive-conductor/backend/tests` (+9), all in
`test_google_external_principal.py`: end-to-end through the production
`OAuthLoginService` — a bare-host-issuer token authenticates as a non-member
external principal with the same durable key as the canonical form and still
creates no account/link; forged issuer forms (suffix, scheme-downgrade,
prefix, other-host) are denied at token validation with no side effects; a
provider with partial explicit endpoints fails closed at configuration; an
unresolvable `client_secret_vault_key` denies the exchange with
`secret_unavailable`; generic `OAuthError` and unexpected exceptions map to
`provider_rejected` without creating anything.

## Gate evidence at the candidate tree

- `coverage report --fail-under=87` on the combined publish-set producers
  (maistro-core, canvas, evolve, rsi, bootstrap suites + the MinIO archive leg
  against a real MinIO server) = 93–94%, above the 87% floor.
- `scripts/check-diff-coverage.py coverage.xml --base 1e8e74cef` (the develop
  base) = ok: every measured changed file ≥90% lines / ≥80% branch arcs,
  including the previously-partial `google.py` arcs (non-string issuer,
  hosted-domain validation) and the previously-uncovered
  `authenticate_external_principal` failure mappings.
- `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'` = 1201 reviewed identities = 1201 findings (no ledger
  amendment).
