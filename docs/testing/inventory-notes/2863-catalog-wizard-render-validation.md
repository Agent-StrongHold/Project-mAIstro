---
inventory-delta:
  packages/maistro-catalog/tests: +3
---
# 2863-catalog-wizard-render-validation

Three tests pinning the wizard-step render contract that `ProductTemplate.render_wizard_step`
gained when it started wiring per-field validation into `FieldRender`:

- `test_template_render_wizard_step_field_validation_error` — a non-empty but invalid
  value (`child_name` failing its pattern) attaches `FieldRender.error` and blocks the
  step (`is_complete`/`can_advance` False), even though the required field is filled.
- `test_template_render_wizard_step_missing_required_error` — a missing required field
  renders with the exact `<label> is required` error text while sibling fields stay clean.
- `test_template_render_wizard_step_optional_field_error_blocks_advance` — an optional
  field's validation error (`favorite_animal` select, jungle-coloring template) also
  blocks the step, and clearing the invalid value restores completeness. This pins the
  "no field-level validation errors, required or optional" completeness rule, which is
  stricter than the old value-presence-only check.

No production test count changes elsewhere; `validate_input` tests (errors/warnings
dictionaries) are untouched and remain the dictionary-shaped contract, while these three
cover the rendered-field (`FieldRender.error`/`FieldRender.warning`) shape used by UI
consumers.
