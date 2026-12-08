---
inventory-delta:
  packages/maistro-core/tests: +6
---
# #2706 Unpinned-issuer provider through the production JWKS verifier

Coverage-gate repair for PR #2742 at head `81855d7f8b`. The diff-coverage gate
(`scripts/check-diff-coverage.py`, per file, 90% lines / 80% branch arcs) failed
on `packages/maistro-core/src/maistro/auth/oauth.py`: 85.7% of 7 changed lines,
line 213 uncovered — the `return None` arm of `_admitted_issuers()`, the helper
the previous repair round (`2706-google-issuer-admission.md`) introduced to
admit Google's two documented issuer spellings.

The arm was reachable only through a provider configured with `issuer=None`,
and no core test drove that shape through `JWKSIdTokenVerifier`: every test in
`tests/auth/` pins `issuer`, and the two non-auth constructions of
`OAuthProviderConfig` (`test_container_wiring.py`, `security/test_outbound_policy.py`)
never verify an id_token. The hive-conductor producer cannot record core files
(`--source=packages/hive-conductor/backend`), so CI's combined data left the
line uncovered exactly as a scoped run did.

`issuer=None` is a pre-existing contract, not new behavior: before #2706 the
verifier already skipped the issuer check in PyJWT (`verify_iss: False`) and in
the shared claim checks when no canonical issuer was configured, pinning the
provider by its JWKS URL alone. `_admitted_issuers` keeps that (`None` = skip)
and `extra_issuers` does not change it. This round makes the contract a tested
one instead of an untested default.

## Why the counts moved

`packages/maistro-core/tests` (+6), all in `tests/auth/test_oauth.py`. Five
drive the production `JWKSIdTokenVerifier` through `exchange_code` against a
mocked JWKS with real RS256 tokens:

- an `issuer=None` provider admits a JWKS-signed token without consulting
  `iss` — parametrized over the canonical-looking spelling, the bare host and a
  foreign issuer string (+3);
- skipping `iss` skips only `iss`: a foreign signing key, wrong audience, an
  expired token, a nonce mismatch and a missing subject are each still refused
  on the same path (+1);
- `extra_issuers` without a canonical `issuer` is not a pin: the provider stays
  unpinned rather than silently admitting exactly the aliases. The product
  layer (`OAuthLoginService._core_provider`) refuses to build a generic
  provider without `issuer`, which is what keeps that shape library-only (+1).

The sixth covers the arc the line fix uncovered (+1): with line 213 covered,
the gate moved to its branch floor and reported 3/4 changed arcs in `oauth.py`,
`225->226` never taken — the shared claim check's own issuer refusal, which the
public path cannot reach because PyJWT rejects a mismatched `iss` first with
the same admitted set. `_validate_oidc_claims` is therefore driven directly:
it admits exactly `issuer + extra_issuers`, refuses everything else (including
a near-miss of an alias and non-string `iss` values, without a `TypeError`),
and skips `iss` for an unpinned provider while still enforcing the nonce.

## Regressions these tests pin

Mutating `_admitted_issuers` so `issuer=None` yields an empty allowlist fails
the five public-path tests (the negative one through its nonce case, since the
issuer mismatch then fires first); mutating it so the aliases alone become the
pin fails the pin test; mutating it to `None` always — the issuer check off at
both layers — fails the claim-check test. All three mutants were run in-process
against the new tests; each was detected.

## Gate evidence at the candidate tree (CI-parity, local)

- `coverage run --branch --source=packages/maistro-core/src/maistro -m pytest
  packages/maistro-core/tests --timeout=30 -q` (the `coverage-unit` core leg):
  18704 passed, 1405 skipped, 7 xfailed; then the `coverage-hive` leg
  (`--source=packages/hive-conductor/backend`, full backend suite): 5082 passed,
  121 skipped; `coverage xml` over both; `scripts/check-diff-coverage.py
  coverage.xml --base eba7d05afd` = **ok** (6 changed files measured, every one
  ≥90% lines / ≥80% branch arcs). `oauth.py` went from 85.7% of 7 changed lines
  (line 213 uncovered) and 3/4 changed branch arcs (225→226 never taken) to
  7/7 lines and 4/4 arcs. Before this round the line failure masked the branch
  failure: the gate reports the line floor first and only then the arc floor.
- `coverage report --include="packages/maistro-core/src/maistro/*" --fail-under=87`
  = 94% (81,599 statements). This round adds tests and no source, so the
  publish-set floor cannot move because of it.
- `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'` = 1201 reviewed identities → 1201 findings (no ledger
  amendment; no source changed). `ruff check .` / `ruff format --check .` clean;
  `mypy packages/maistro-core/src/maistro/auth` clean;
  `check-suite-inventory.py --suite packages/maistro-core/tests` = ok (20116).

Not measured here: the canvas/evolve/rsi/bootstrap and MinIO archive legs of
the publish-set floor, and the live CI rollup at the new head.
