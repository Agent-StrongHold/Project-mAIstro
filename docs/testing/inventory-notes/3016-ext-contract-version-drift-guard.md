---
inventory-delta:
  packages/maistro-ext-harness/tests: +24
---
# 3016-ext-contract-version-drift-guard

Epic #938 slice 2 (`ext-sdk-contract-version-drift-guard`, gap G1): the
extension contract version is stated as three independent literals —
`maistro_ext_sdk.contract.EXTENSION_CONTRACT_VERSION` (SDK),
`maistro.extensions.compat.CONTRACT_VERSION` (host) and
`maistro_ext_harness.contract.CONTRACT_VERSION` (harness) — and nothing tied
them together. Added `packages/maistro-ext-harness/tests/test_contract_version_drift.py`
(+24 tests, 0 removed):

- the guard proper: the three literals agree (static AST over the checkout,
  since the harness suite runs with the product installed but not the SDK);
- shape refusals for each statement (missing, rebound, nested-only, derived,
  alias, annotated-literal control) so a reshaped constant fails by name;
- negative controls on fabricated modules — one-sided bump, laggard, three-way
  split, non-version value, coordinated bump — proving the comparison fails
  naming the drifted party and passes a coordinated move;
- side doors closed: the SDK's short spelling stays an alias, and no fourth
  `*CONTRACT_VERSION*` literal hides in the three trees;
- the bump procedure doc (`docs/extensions/contract-version-bump-procedure.md`)
  must name the guard, each literal's file and constant;
- a runtime cross-check that the scanned file is the module Python executes.

Negative controls were also run against the real tree (each reverted): bumping
only the harness, SDK or host literal fails `test_three_contract_version_literals_agree`
with `file:line`, the value and the procedure; bumping all three passes.
