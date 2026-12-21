---
inventory-delta:
  packages/maistro-core/tests: +116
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

The three-test delta from +113 to +116 pins the destination surface added in
repair: `ToolDescriptor.destination()` (origin + validated path prefix +
relative path, explicit port rendering, `None` for an unknown operation id)
and the certification pass detail now naming the exact destinations a
validated artifact reaches. The same repair decomposed five C-ranked
validation blocks of `descriptors.py` (`_parse_base_url`,
`_validate_output_fields`, `_parse_path_placeholders`, `_validate_pagination`,
`_validate_error_mapping`) into single-purpose helpers with identical
behavior and messages — the 113 original tests pass unmodified — which keeps
the xenon count ratchet at its 122 baseline without banking new debt.
