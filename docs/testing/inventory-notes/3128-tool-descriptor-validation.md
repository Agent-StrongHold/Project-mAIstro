---
inventory-delta:
  packages/maistro-core/tests: +113
---
# 3128-tool-descriptor-validation

One hundred thirteen collected node IDs added to
`packages/maistro-core/tests/extensions/test_tool_skill_descriptors.py` for the
data-only tool descriptor artifact (M9 PI-3, #3128): JSON and safe YAML
normalizing onto one validated representation with canonical-bytes round trips
and content equivalence; fail-closed rejections for duplicate keys (JSON at any
depth and YAML mappings — both stdlib parsers silently keep the last key, and
two dedicated tests pin that the production strict loaders refuse what the
defaults accept), unrecognized operations and unknown keys, YAML object tags,
embedded secret material, unsafe destinations (operation paths and transport
origins, parametrized), privilege escalation both inside the artifact and
across documents (`validate_against_contract`), and invalid mappings (error
statuses/codes, path-placeholder mapping, pagination bounds — all
parametrized); the code-entrypoint registration flow pinned as unchanged; and
the certification `descriptor-documents` check (not-applicable / pass /
fail / bundle binding, plus end-to-end `certify` runs refusing a failing
descriptor and earning `descriptor.validated` on a pass).

Supporting production changes touch existing suites' subjects but not their
counts: `contracts.py` gains the public `capability_effect_floor` helper
(refactor of the existing implied-floor computation in
`ExtensionContract.effect_floor` — the existing
`test_tool_skill_contracts.py` classification tests pass unmodified), and
`certification.py` gains the `DescriptorDocumentCheck` class and its
`DESCRIPTOR_CHECK_ID` (no existing check or profile behavior changed; the
existing certification tests pass unmodified).
