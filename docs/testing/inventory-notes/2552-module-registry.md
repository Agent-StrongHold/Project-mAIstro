---
inventory-delta:
  packages/hive-conductor/backend/tests: +65
  packages/maistro-core/tests: +2
---

# Inventory note — #2552 host-owned module registry (M3-E)

Sixty-three node IDs added to `packages/hive-conductor/backend/tests`, all in
`test_module_registry.py`; no test removed or renamed. The salvage repair adds
two more nodes there: `test_instantiation_enforces_a_root_level_enum_on_the_payload`
and `test_only_home_hosted_representations_seed_region_kind_defaults`, plus two
in `packages/maistro-core/tests/tools/test_governed_contracts.py`, for the
honest-enumeration repair of the host validator the registry defers to (detail
at the end).

The registry (`services/module_registry.py`) is the host-owned catalog of
first-party Workspace modules, representations and governed actions (#2552,
contract #2551). Its consumer seam lives in `services/home_layouts.py`: both
Home write doors (the user route and the Workspace Agent chat tool) now pass
through `module_registry.validate_regions`, so a composition no registered
module governs — or whose module is currently gated off — is refused for
user and Agent alike. `home_layouts.py` itself adds no tests; the shipped
`test_home_layout_service.py` / `test_home_routes.py` suites pass unchanged
(67 passed), because every first-party module is available by default.

Coverage of the acceptance criteria, per test:

- Vocabulary anti-drift: `test_region_kind_vocabulary_matches_the_home_layout_store`,
  `test_resource_type_vocabulary_matches_the_home_layout_store` pin the
  registry's kind/resource vocabularies to `home_layouts`' shipped ones
  (the `maistro.extensions.ui` pattern: mirror by test, no import edge).
- Registration without routes: `test_first_party_modules_register_without_routes`,
  `test_every_home_region_kind_is_governed_by_a_first_party_module`,
  `test_default_layout_validates_against_the_production_registry`.
- Schema rejection: `test_invalid_config_schema_is_rejected_at_registration`,
  `test_schema_advertising_unknown_keys_is_rejected`,
  `test_instantiation_validates_config_against_the_typed_schema`,
  `test_unknown_descriptor_envelope_version_fails_closed`.
- Duplicate IDs: `test_duplicate_module_id_is_refused_even_at_a_different_version`.
- Incompatible host/version: `test_instantiation_rejects_incompatible_host_and_resource_type`,
  `test_unknown_version_fails_honestly_naming_the_registered_one`,
  `test_discovery_by_host_and_resource_type`,
  `test_incompatible_dependency_version_is_refused`.
- Hostile payloads: `test_action_smuggling_an_endpoint_field_is_rejected`,
  `test_action_with_both_refs_or_neither_is_rejected`,
  `test_unknown_service_seam_is_refused_at_registration`,
  `test_unknown_permission_string_is_refused`,
  `test_hostile_descriptor_text_is_refused` (parametrized),
  `test_hostile_resource_references_are_refused` (parametrized).
- Revoked access / honest unavailability: `test_capability_action_refuses_a_principal_without_the_permission`,
  `test_capability_action_refuses_when_assigned_but_not_elevated`,
  `test_seam_action_refuses_without_the_permission`,
  `test_capability_action_fails_honestly_when_the_provider_is_absent`,
  `test_seam_action_fails_honestly_when_the_handler_does_not_resolve`,
  `test_gated_module_is_excluded_from_discovery_and_reported_on_demand`,
  `test_unavailable_dependency_hides_the_dependent_module`,
  `test_unavailable_module_refuses_instantiation`,
  `test_action_resolution_refuses_an_unavailable_module`.
- Registration refusals, exhaustive: every descriptor validator's refusal
  branch is exercised (bad ids/versions/gates, duplicate ids, unknown
  permissions/hosts/kinds/resource types/scopes, empty and oversized text,
  schema shape/depth/items/properties refusals) —
  `test_dependency_with_bad_id_or_version_is_refused` through
  `test_schema_rejections_for_shape_depth_and_items`,
  `test_available_gate_and_dependency_paths_report_available` covers the
  available-gate/dependency paths.
- Array `items` refusals (salvage): `test_schema_rejections_for_shape_depth_and_items`
  also proves an `items` schema clears the same closed-key/type/structural
  checks as a top-level property — smuggled `minLength`, an unsupported item
  type, and an item object requiring undeclared properties are all refused.
  Red-before: against the pre-salvage check (`items.get("type") in
  _SCHEMA_TYPE_NAMES` only), HEAD **admitted** the smuggled-`minLength` and
  undeclared-required payloads (observed by running HEAD's extracted
  `_check_schema_property` on the exact payloads); the salvage recurses
  `items` through `_check_schema_property` so admission matches what the host
  validator (`contracts._validate_schema_value`) actually enforces on array
  contents.
- Real Goal/backlog registration: `test_first_party_modules_instantiate_against_a_real_goal_and_backlog_item`
  creates a canonical Goal through `maistro.goals.sqlite_store` and a real
  backlog item through `services.backlog.create_item`, instantiates the
  first-party representations against both, and stores the regions through
  the shared `home_layouts.save_layout` path.
- User/Agent shared seam: `test_home_save_and_agent_compose_share_the_registry_seam`,
  `test_public_save_path_consults_the_registry`.

Salvage addendum — honest Home defaults. `register()` used to seed
`_kind_defaults` from every representation; an editor-only representation
(`hosts=("editor",)`) could become the default for its region kind, so Home
would advertise and validate a region that `instantiate(host="home")` refuses
— and it would hijack the default from a later Home-hosted module via
`setdefault`. Now only representations hosted on `home` seed the defaults.
`test_only_home_hosted_representations_seed_region_kind_defaults` pins both
directions. Red-before: against the pre-salvage `register()` (guard stripped
in a temp copy, worktree untouched), the editor-only representation seeded
`_kind_defaults["note"] == ("core.editoronly", "editor.card")` and
`validate_regions` **accepted** a Home `note` region it cannot instantiate,
and it kept that hijacked default even after a Home-hosted module registered;
the current code refuses the ungoverned region and seeds the Home-hosted
default.

Salvage addendum — honest enumeration in the host validator. The registry's
schema story leans on `maistro.tools.contracts.validate_tool_arguments`: a
schema it admits is one the validator can enforce at instantiation. Two gaps
closed, each with a test on both sides of the seam:

- Root-level `enum` was admitted by the registry (`enum` is a closed schema
  key) but never enforced — `validate_tool_arguments` only checked enums on
  nested property values. Now the root object's own `enum` is checked
  (`contracts.py` calls `_reject_wrong_enum` before the type check), proven in
  `test_governed_contracts.py::test_root_enum_violation_refuses_and_the_permitted_value_stays_open`
  and mirrored on the registry seam by
  `test_module_registry.py::test_instantiation_enforces_a_root_level_enum_on_the_payload`
  (`SchemaRejected` for the violating payload, the permitted payload instantiates).
- A malformed `enum` declaration (not a list/tuple) crashed with `TypeError`
  on nested values and slipped through at the root; it now refuses with a
  typed `ToolArgumentError` — `test_malformed_enum_declaration_refuses_rather_than_admits`.
  Red-before: HEAD's `validate_tool_arguments` **admitted** both payloads
  (observed on HEAD-extracted code); the salvage refuses both.

Red-before evidence: `test_public_save_path_consults_the_registry` fails
against the unwired save path (with the two `_validate_module_kinds` calls
removed from `save_layout`/`compose_adaptive`, `save_layout` stores the
ungoverned composition instead of refusing: observed `1 failed, 2 passed`
for the seam trio at the unwired tree). The remaining registry tests fail
directly if their named validation is removed (each asserts a typed
refusal the pre-#2552 tree cannot produce).
