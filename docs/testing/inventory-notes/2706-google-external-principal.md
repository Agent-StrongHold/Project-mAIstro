---
inventory-delta:
  - suite: maistro-core/tests/auth
    added: 16
    removed: 0
    reason: "Google OIDC verifier coverage (issuer/subject stable key, hosted-domain admission, email-not-identity, fail-closed claim validation) for #2706."
  - suite: hive-conductor/backend/tests
    added: 6
    removed: 0
    reason: "Google external-principal product wiring: canonical endpoint derivation, verified principal without account/membership/link/session, hosted-domain rejection, replay/state failure, provider failure, email-collision does not collapse identity (#2706)."
---

# #2706 Google OIDC + non-member external principal

Adds Google OIDC provider specialization (`iss|sub` stable identity key) and
`OAuthLoginService.authenticate_external_principal()` which verifies OIDC identity
but does not create a Hive account, identity link, Workspace membership, admin, or
session. Email remains contact metadata only.
