---
inventory-delta:
  packages/maistro-core/tests: +1
---
# 3028-preflight-models-no-import-surface (+1)

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->

Issue #3028 (slice `m9c-private-import-boundary-proof` of epic #940) asks for
a structural assertion that the compatibility models expose no import
surface. The compat/negotiation half already had it
(`test_compat_metadata_model_has_no_importable_name_field`,
`test_host_metadata_has_no_application_version_field`,
`test_reports_never_leak_private_module_paths` in
`packages/maistro-core/tests/extensions/test_compat.py`); the preflight half
had only behavioral proofs (evaluation never imports the entrypoint or the
target release) plus the module-import AST check — nothing pinned the
*models'* shape.

The one new case in `packages/maistro-core/tests/extensions/test_preflight.py`
(`test_preflight_models_expose_no_import_surface`) closes that half:

- exact dataclass-field sets for `ParsedManifest` (the manifest's parsed view
  must keep dropping the entrypoint the raw manifest carries) and
  `TargetHostContract`;
- no `module`/`entry`/`import`/`path`-shaped field name on
  `ExtensionPreflightRow` or `PreflightReport`;
- the canonical JSON of a report built from an entrypoint-bearing manifest
  contains no `maistro.` prefix, no `.py`, and no `import` — the wire format
  a host or CI artifact reads cannot start naming code.

Docs-only scope elsewhere: no product code, no fixture, no parametrized
expansion — one structural case. Kill shown by injecting an
`entrypoint_module` field into a shadow copy of `ParsedManifest` and running
the case with `-o pythonpath=<shadow>`: it fails on the exact-set assertion
naming the injected field.
