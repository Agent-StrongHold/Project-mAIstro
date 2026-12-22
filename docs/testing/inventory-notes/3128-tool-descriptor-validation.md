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

Verification record (issue #3128 acceptance criterion 4): exact revision —
branch `auto-3128-3128-validate-data-only-tool-descriptors-in`, implementation
commit `a462ec481` (feat(extensions): validate data-only tool descriptors in
the extension host) merged with develop tip `a680c0422` as `08396129e`, then
validated at `aedfc8723` (gate repair `0b679c812`: xenon Boy-Scout refactor,
vulture consumption fixes, provenance re-derivation, +3 destination tests;
`d8c12aa28` this doc-only note; `aedfc8723` the strict-YAML compose-then-load
rework that clears bandit B506 without a nosec); this paragraph is doc-only
and adds no code. Exercised entrypoints:
`maistro.extensions.tool_skill.descriptors` (`parse_tool_descriptor`,
`validate_against_contract`, `equivalent`, `canonical_json_bytes`,
`ToolDescriptor.canonical_document/to_canonical_bytes/destination/
effect_floor/reversibility`), `maistro.extensions.certification`
(`DescriptorDocumentCheck` / `DESCRIPTOR_CHECK_ID = "descriptor-documents"`,
`certify`, `CertificationProfile`, `ExtensionBundle`),
`maistro.extensions.tool_skill.contracts.capability_effect_floor` (the one
capability floor table shared with the manifest contract), and the untouched
historical flow (`ExtensionContract.from_manifest`, `ExtensionToolCatalog
.register`, `ToolEntrypoint.from_object`). Commands and results at
`0b679c812`: `uv run pytest
packages/maistro-core/tests/extensions/test_tool_skill_descriptors.py -q` —
116 passed, 0 skipped, 0 xfailed; `uv run pytest
packages/maistro-core/tests/extensions/ -q` — 1485 passed, 5 skipped (the
skips are the pre-existing opt-in `test_extension_scaffold.py` E2E gated by
`MAISTRO_TEST_EXTENSION_SCAFFOLD_E2E`; none are in the descriptor suite, so
no required acceptance case is established by a skipped case); `uv run mypy
--strict packages/maistro-core/src` under CI's `uv sync --locked
--all-extras` — Success: no issues found in 990 source files; `uv run ruff
check .` and `uv run ruff format --check .` clean;
`RATCHET_BASE_REV=origin/develop uv run python scripts/check-radon-baseline.py`
— 122 → 122, 0 stale; CI-arg xenon scan (`--max-absolute B --max-modules B
--max-average A -i third_party packages/maistro-*/src`) — 122 blocks
(= baseline), 0 module-rank, 0 average;
`RATCHET_BASE_REV=origin/develop uv run python scripts/check-vulture-baseline.py
packages/*/src --min-confidence 60 --exclude '*/third_party/*'` — 1253 → 1253,
0 unclassified, 0 never-allowlist; CI-arg bandit (`bandit -r
packages/maistro-core/src packages/hive-conductor/backend
packages/maistro-server/src -ll --confidence-level=medium`) — 0 Medium+
findings; `uv run python scripts/capture-baseline-provenance.py
--mode verify` reproduces all three provenance artifacts;
`check-reachability.py` — 1696 modules / 78 unreachable, no new;
`check-stale-baselines.py`, `check-model-egress.py`, and
`check-suite-inventory.py --suite packages/maistro-core/tests` all exit 0.
Exclusions: descriptor registration/execution rides the existing governed
tool surface in a later slice — this slice validates and normalizes (the
public parse/cross-check API plus the `descriptor-documents` certification
gate) but does not wire descriptor-defined tools into `ExtensionToolCatalog`
execution or exercise an Invocation path end-to-end; `destination()` is
consumed today by the signed certification report, and its execution-time
consumer lands with that later slice. The `descriptor-documents` check is
available to profiles but deliberately not required by
`PUBLICATION_PROFILE`, so historical packages certify unchanged (pinned by
test).
