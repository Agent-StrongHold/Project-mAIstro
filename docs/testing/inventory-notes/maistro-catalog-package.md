---
inventory-delta:
  packages/maistro-catalog/tests: +40
---

# maistro-catalog Package Test Inventory

Added 40 tests for the new `maistro-catalog` package covering:

## ProductTemplate Tests (12 tests)
- `test_load_dragons_new_friend_template` - Load BookMaker dragons-new-friend template from YAML
- `test_template_required_variables` - Parse required variables with validation rules
- `test_template_optional_variables` - Parse optional variables with placeholders
- `test_template_wizard_steps` - Parse wizard steps with field mappings
- `test_template_validate_input_valid` - Validate complete valid input
- `test_template_validate_input_missing_required` - Reject missing required fields
- `test_template_validate_input_invalid_pattern` - Reject input failing regex pattern
- `test_template_validate_input_out_of_range` - Reject numeric input out of range
- `test_template_get_variable_spec` - Retrieve variable spec by ID
- `test_template_render_wizard_step` - Render wizard step with partial data
- `test_template_render_wizard_step_complete` - Render wizard step with all required fields
- `test_template_versioning_and_parent_lineage` - Version increments, parent lineage coerces to UUID, degenerate ids/versions rejected

## ProductFormat Tests (9 tests)
- `test_load_picture_book_format` - Load picture book format from YAML
- `test_load_picture_book_landscape_format` - Load landscape picture book format
- `test_load_coloring_standard_format` - Load standard coloring book format
- `test_load_coloring_premium_format` - Load premium coloring book format with themes
- `test_format_print_cost` - Calculate print cost for quantities
- `test_format_margin` - Calculate margin (retail - print cost)
- `test_format_dimensions_in_points` - Convert dimensions to points (1/72 inch)
- `test_format_spine_width` - Calculate spine width from page count
- `test_format_cover_dimensions` - Calculate full cover dimensions

## Non-Book Template Tests (6 tests)
- `test_load_jungle_coloring_template` - Load coloring book template (non-book pattern)
- `test_coloring_template_variables` - Verify required variables (text, number)
- `test_coloring_template_optional_variables` - Verify optional variables (select, boolean)
- `test_coloring_template_validate_boolean` - Validate boolean field input
- `test_coloring_template_validate_select` - Validate select field with valid option
- `test_coloring_template_validate_invalid_select` - Reject invalid select option

## Widget Manifest Tests (4 tests)
- `test_create_widget_manifests` - Create three canonical widget manifests
- `test_product_form_manifest` - Product form widget with configure capability
- `test_wizard_step_manifest` - Wizard step renderer widget
- `test_catalog_picker_manifest` - Catalog picker widget with browse/select capabilities

## Load All Tests (2 tests)
- `test_load_all_templates` - Load all templates from directory
- `test_load_all_formats` - Load all formats from directory

## CLI Tests (4 tests)
- `test_cli_lists_templates` - `maistro-catalog templates` lists the loaded catalog
- `test_cli_shows_template_detail` - `maistro-catalog template <slug>` renders one template in full
- `test_cli_unknown_template_fails` - Unknown slug exits non-zero (honest failure, no fabricated output)
- `test_cli_widgets_expose_capability_refs` - `maistro-catalog widgets` renders the three manifests with their canonical capability refs

## Protocol Conformance Tests (3 tests)
- `test_product_template_protocol` - ProductTemplate conforms to protocol
- `test_product_format_protocol` - ProductFormat conforms to protocol
- `test_widget_manifest_protocol` - WidgetManifest conforms to protocol

Total: 40 tests added for the new maistro-catalog package (35 from the initial
implementation round, +4 CLI tests and +1 versioning/lineage test from the
verifier-evidenced repair rounds).
