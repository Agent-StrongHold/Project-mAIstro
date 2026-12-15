---
inventory-delta:
  packages/maistro-catalog/tests: +2
---

# 2863-catalog-wizard-field-validation

Two tests pinning the fail-closed contract `ProductTemplate` gained for wizard
steps that reference variables which do not exist. `render_wizard_step` resolves
step field IDs to variable specs and drops the ones matching nothing, so before
this validator a typo'd field ID silently vanished from the render and a step
naming only ghost fields reported `is_complete=True` while never collecting the
field it claims to present.

- `test_wizard_step_unknown_field_rejected` — constructing a
  `maistro_catalog.types.ProductTemplate` whose wizard step names an unknown
  variable raises `ValidationError` naming both the step id and the ghost field.
- `test_wizard_step_unknown_field_fails_closed_via_yaml` — a catalog YAML file
  with a typo'd wizard field id fails `load_template_from_yaml` loudly (no
  silent skip through the loader's warning path).

Both fail against the pre-validator model: the constructor accepted the ghost
field and the loader returned a template whose step rendered empty and complete.
