---
inventory-delta:
  packages/maistro-ext-sdk/tests: +12
---
# 3034-scaffold-sdk-templates

Issue #3034 (slice `scaffold-m9e-sdk-templates` of epic #942): bind the
`maistro-ext-sdk new` family templates to the landed provider/connector/
tool-Skill SDKs instead of emitting placeholder data-only objects.

## What changed

- `packages/maistro-ext-sdk/src/maistro_ext_sdk/manifest.py`: the closed
  family vocabulary (`ExtensionFamily`) gains `provider-adapter` (ADR-105)
  and `connector-source` (ADR-100526-be49) — added through the SDK's own
  contract module, per the slice scope, not invented in a template.
- `packages/maistro-ext-sdk/src/maistro_ext_sdk/scaffold.py`: the `skill`,
  `mcp-gateway`, and `capability-provider` templates now emit the landed
  protocol shapes (`SkillEntrypoint` fields; connector descriptor +
  structural source; `ProviderAdapterSpec` data + pure hooks), and two new
  families (`provider-adapter`, `connector-source`) scaffold the epic's
  package shapes. Every generated module still imports only the standard
  library; canonical types stay in the host, which binds the generated data
  and functions at load time. Generated manifests declare per-family
  authority (capabilities/effects/network/secrets — references only).
- `packages/maistro-ext-harness/src/maistro_ext_harness/contract.py` and
  `scripts/check-extension-scaffold.py`: mirror the vocabulary so the two
  new families are conformed and certified in fresh venvs by the CI gate.
- `docs/extensions/manifest-reference.md`: family table rows for the two
  new families.

## Tests (+12 net in `packages/maistro-ext-sdk/tests`)

- `test_scaffold_offers_exactly_the_closed_family_vocabulary` pins the
  scaffold's `--family` choices to the manifest vocabulary (exact tuple).
- `test_landed_protocol_shapes_are_family_pinned` replaces the old
  only-tool-claims-a-handler pin with per-family landed-shape assertions.
- `test_every_family_declares_only_authority_its_sample_uses` pins the
  per-family manifest authority (least authority both ways).
- `TestScaffoldedPackagesBindTheLandedSDKs`: the acceptance proofs —
  tool/skill entrypoint objects accepted by `ToolEntrypoint`/
  `SkillEntrypoint.from_object` on the platform contract; the provider
  specs through `ProviderAdapterSpec.model_validate` +
  `run_adapter_conformance` over a host wrapper; the connector sources
  through `run_connector_conformance` directly (stdlib-only structural
  implementations); descriptor secret references documented; and the
  no-secret-material-in-package-config AST scan.
- `test_scaffolded_projects_of_every_family_run_harness_conformance`
  extends the harness anchor from tool-only to every family.
- Existing structural tests now run over all seven families (+7 loop
  iterations each, no new cases), and the mutation-contracts test follows
  the template/signature changes (no net case change).

## Out-of-tree proof (not a pytest delta)

`python3 scripts/check-extension-scaffold.py` (CI gate) now round-trips
seven families: scaffold → wheel → fresh venv → validate → sample tests →
harness conformance → certify/sign/verify → mutated-byte refusal.
