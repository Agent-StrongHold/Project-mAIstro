---
inventory-delta:
  tests/: +2
  packages/maistro-core/tests: +10
  packages/maistro-server/tests: +3
---

# #2724: verified external principal at the shipped interaction door

The verify rounds through `7c1f803fdd` executed the same three `--runxfail`
failures on every pass: the impersonation probes
`test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]` and
`[settlement]` (the shipped door authorized on the self-asserted
`X-External-Identity` header — a forwarded link plus a copied contact string
could reveal and settle someone else's interaction) and the in-memory
reconstruction probe (kept: the shipped composition is the durable store, and
its restart evidence lives at the store seam on real PG).

What landed:

- `maistro.interactions.principal` — the verified external principal seam:
  `VerifiedExternalPrincipal` (with a canonical injective `(provider, subject)`
  binding shared with the product invitation service's `RecipientIdentity`),
  the `ExternalPrincipalVerifier` protocol the host implements, and the
  fail-closed `RefusingExternalPrincipalVerifier`.
- `maistro_server.api.interactions` — the external routes now resolve invites
  against the binding of a principal the composed verifier vouches
  (`X-External-Proof`); the retired identity header is gone from the routes,
  the OpenAPI surface and the CORS allow-list; an absent, malformed or
  untrusted credential answers 401 with the uniform refusal detail;
  `create_invite` refuses a contact string as the binding identity (422).
- `maistro_server.main` composes the refusing verifier at startup, so an
  uncomposed deployment fails closed rather than permissively; hosts install
  their OIDC-backed verifier via `configure_principal_verifier` (A2/#2706
  composition, `OAuthLoginService.authenticate_external_principal` is the
  reviewed producer).
- `scripts/external_interaction_certification.py` — A2 detection now excludes
  composition/consumption vocabulary (`RefusingExternalPrincipalVerifier`,
  `configure_principal_verifier`, `ExternalPrincipalVerifier`): the seam, the
  door that delegates to it, and the startup that composes the refusing
  default are not federated verification, so they cannot unlock AC1/AC2 the
  way the header-comparison gateway never could.
- The impersonation probes are no longer strict xfails: they are real
  regression nodes (copied contact refused 401; a validly-verified different
  principal refused 404 exactly like a forgery; no settlement on refusal),
  citable for the `forwarded_link` vector. The gate-rule pins in
  `tests/test_external_interaction_certification.py` were updated for both
  directions of that flip (refused-xfail still refused for `restart`;
  repaired node now accepted as coverage).

Test-count deltas (this note):

- `packages/maistro-core/tests` +10: the new seam unit suite
  `test_principal_seam_2724.py` pins the canonical binding's form, injectivity
  and bounds, the parser's closed acceptance, identity-rename stability,
  model closure, monotonic floor satisfaction, and the refusing verifier's
  fail-closed posture.
- `tests/` +2: one for
  `TestAdjacentProductionSources::`
  `test_non_member_gateway_is_not_federated_identity_evidence` gaining the
  `packages/maistro-core/src/maistro/interactions/principal.py` case, and one
  for the new weak-factor vector node
  `TestAC2WeakFactorBoundary::
test_weak_factor_below_the_composed_policy_is_refused_and_inert`
  (the deployment-composed assurance floor is enforced by the door; the
  `weak_factor` vector moves out of BLOCKED_VECTORS into COVERED_VECTORS).
- `packages/maistro-server/tests` +3:
  `test_unverified_credential_returns_401`,
  `test_missing_proof_credential_returns_401`,
  `test_create_refuses_a_contact_string_as_the_binding_identity`,
  and `TestVerifierNotConfigured::test_view_returns_503_without_a_verifier`
  replaced the header-claim negative tests one-for-one with two net-new
  refusals (unverified credential, verifier not composed) plus the binding
  validation pin.
- `tests/test_external_interaction_production_vectors_2724.py` is unchanged in
  collected-node count (34): the two impersonation nodes moved from strict
  xfail to passing, `[reveal]`/`[settlement]` parametrization unchanged.

Executed battery at this tree: vectors 33 passed / 1 xfailed (default),
1 failed / 33 passed under `--runxfail` (only the in-memory reconstruction
probe, by construction); certification suite 154 passed; A6 + composition
37 passed; core interactions 52 passed / 17 skipped; certification gate
`--json --gate` ADMISSIBLE exit 0.
