---
inventory-delta:
  packages/maistro-core/tests: +16
  packages/hive-conductor/backend/tests: +33
---

# #2706 Google OIDC + non-member external principals

Adds the Google OIDC provider specialization (`iss|sub` stable identity key,
optional hosted-domain admission) and
`OAuthLoginService.authenticate_external_principal()`, which verifies an OIDC
identity but creates no Hive account, identity link, Workspace membership,
admin, or session. Email remains contact metadata only.

## Why the counts moved

`packages/maistro-core/tests` (+16): new
`tests/auth/test_google.py` — canonical endpoint derivation, admitted-issuer
normalization (both documented Google issuer forms, nothing else), `iss|sub`
identity key independent of email, and fail-closed claim validation (missing
`sub`/`iss`, hosted-domain mismatch, hosted-domain absent when required).

`packages/hive-conductor/backend/tests` (+34):

- `test_google_external_principal.py` (27): product wiring through the real
  `OAuthLoginService` — canonical authorization URL with PKCE S256; a verified
  external principal yields no user, no identity link and no token; hosted-domain
  rejection; state replay; browser-state mismatch refused *before* state is
  consumed; unknown provider; provider failure; same-email distinct subjects not
  collapsed; and the `OAuthProviderSettings` contract for the Google flags
  (flag-only selection, no pinned endpoints, not combinable with Entra,
  bare-domain hosted domain).
- `test_entra_oauth_wiring.py` (+6): `ProductIdTokenVerifier` dispatch for the
  Google specialization by the configured provider mapping rather than the
  literal provider name.

The dispatch tests are the regression for a real defect found in review of the
first cut: the config builder selected the Google specialization for any
provider carrying `google_provider`/`google_allowed_hosted_domain`, but the
verifier dispatched on the literal name `google`. A Google Workspace deployment
that named its provider anything else therefore had its canonical endpoints
derived yet its tokens verified by the generic JWKS path — which, because
Google's issuer is one constant for every Workspace, silently dropped the
hosted-domain check (the deployment's only permitted-tenant control) and the
stable `iss|sub` key. Each of those tests fails against the pre-fix sources with
`DID NOT RAISE OAuthTokenValidationError` for a foreign hosted domain.

The specialization is now opt-in through the settings flags only, never through
the provider's name, so a pre-existing generic OIDC provider that happens to be
named `google` keeps its explicit endpoints and its already-linked subjects.
