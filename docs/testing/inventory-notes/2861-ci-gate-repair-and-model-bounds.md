---
inventory-delta:
  packages/maistro-core/tests: +2
---

# Workshop CI gate repair and boundary-contract coverage (#2861)

maistro-core gains 2 node IDs:

- `tests/extensions/test_manifest_inspection.py::TestUiContribution::test_ui_ids_over_64_chars_are_refused_to_match_registry_bounds`
  aligns manifest `ui` widget/view id length bounds (64 characters) with
  `WidgetRegistration`, preventing manifests that inspect cleanly from failing
  later during `populate_widget_registry`.
- `tests/workshop/test_workshop_consumer.py::test_workshop_boundary_models_reject_invalid_shapes_and_invariants`
  exercises the closed-vocabulary and invariant refusal paths of
  `maistro.workshop.model` (`parse_host_surface`, `CompositionScope`,
  `WidgetInstance`, `CompositionLayout`, `CompositionRecord`,
  `WidgetRegistration`, `WidgetResolution`, `PackageRequirement`,
  `Worksurface`, `WorkspaceTemplate`).
