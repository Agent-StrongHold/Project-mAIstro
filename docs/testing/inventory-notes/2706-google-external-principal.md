---
inventory-delta:
  packages/maistro-core/tests: +22
  packages/hive-conductor/backend/tests: +45
---

# #2706 Google OIDC + non-member external principals

Adds the Google OIDC provider specialization (`iss|sub` stable identity key,
optional hosted-domain admission) and
`OAuthLoginService.authenticate_external_principal()`, which verifies an OIDC
identity but creates no Hive account, identity link, Workspace membership,
admin, or session. Email remains contact metadata only.

The repair round also closes the Entra dispatch gap (a tenant provider configured
under a non-literal name now reaches the admitted-tenant `tid:oid` verification),
exercises the real JWKS delegate at the core layer, adds the Google
account-linking consistency test, and refuses a silently-discarded `userinfo_url`
on derived providers.

## Why the counts moved

`packages/maistro-core/tests` (+22): `tests/auth/test_google.py` — canonical
endpoint derivation, admitted-issuer normalization (both documented Google issuer
forms, nothing else), `iss|sub` identity key independent of email, fail-closed
claim validation (missing `sub`/`iss`, hosted-domain mismatch, hosted-domain
absent when required) (+16); plus six tests that drive the **production**
`JWKSIdTokenVerifier` delegate with a real RS256 id_token against a mocked JWKS
(no stub): signature/issuer/audience/expiry/nonce verification then `iss|sub`
normalization, hosted-domain admission after crypto, and fail-closed rejection of
wrong audience, expiry, nonce mismatch and a foreign signing key (+6).

`packages/hive-conductor/backend/tests` (+45):

- `test_google_external_principal.py` (+30): product wiring through the real
  `OAuthLoginService` — canonical authorization URL with PKCE S256; a verified
  external principal yields no user, no identity link and no token; hosted-domain
  rejection; state replay; browser-state mismatch refused *before* state is
  consumed; unknown provider; provider failure; same-email distinct subjects not
  collapsed; the `OAuthProviderSettings` contract for the Google flags (flag-only
  selection, no pinned endpoints, not combinable with Entra, bare-domain hosted
  domain) (+27); plus the account-linking consistency test
  (`authenticate_external_principal` → `link_authenticated_user` → `authenticate`
  all carry the same `iss|sub`, stable across a contact-email change) and two
  settings tests refusing an explicit `userinfo_url` on derived Google/Entra
  providers (+3).
- `test_entra_oauth_wiring.py` (+12): `ProductIdTokenVerifier` dispatch for the
  Google specialization by the configured provider mapping rather than the literal
  provider name (+6); plus Entra dispatch by the configured `entra_tenant_ids`
  mapping under any name (`tid:oid` normalization, foreign-`tid` denial,
  mapping/config tenant-mismatch denial, and the literal-`entra` fail-closed
  fallback) (+6).
- `test_entra_product_wiring.py` (+3): real settings + real RS256/JWKS wiring
  proving a tenant provider named `microsoft`/`corp-entra` reaches the Entra
  admitted-tenant check and the immutable `tid:oid` key (parametrized positive),
  and that a foreign `tid` under a non-literal name is denied at
  `token_validation`.

## Regressions these tests pin

- **Google dispatch by name (first cut).** The config builder selected the Google
  specialization for any provider carrying
  `google_provider`/`google_allowed_hosted_domain`, but the verifier dispatched on
  the literal name `google`. A Workspace deployment that named its provider
  anything else had canonical endpoints derived yet its tokens verified by the
  generic JWKS path — silently dropping the hosted-domain check (Google's only
  permitted-tenant control) and the stable `iss|sub` key. Each dispatch test fails
  against the pre-fix sources with `DID NOT RAISE OAuthTokenValidationError` for a
  foreign hosted domain.
- **Entra dispatch by name (this repair).** The same defect existed for Entra:
  `_core_provider` derives tenant endpoints from `entra_tenant_id` under any name,
  but `ProductIdTokenVerifier` dispatched only on the literal name `entra`. A
  hybrid deployment naming its tenant provider `microsoft` had a tenant-derived
  issuer yet generic verification — the admitted-tenant `tid` check was skipped
  and the raw pairwise `sub` returned. Reproduced: pre-fix `sub = pairwise-subject`,
  fixed `sub = <tid>:<oid>`. The tenant mapping is now the dispatch authority
  (mirroring Google); the literal `entra` name is retained as a fail-closed
  fallback so pre-existing `entra` providers keep their checks and linked subjects.

The specializations are opt-in through the settings flags / tenant id only, never
through the provider's name, so a pre-existing generic OIDC provider that happens
to be named `google` keeps its explicit endpoints and its already-linked subjects.
A derived provider (Entra or Google) refuses an explicit `userinfo_url` rather than
silently discarding it, consistent with the refusal of every other explicit
endpoint URL on a derived form.