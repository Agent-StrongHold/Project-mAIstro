# ATTEMPT-RETRO — issue #2866 (pattern schema + BookMaker as importable data)

## What I tried
- Read the issue from dispatch-context.json (#2866; deps #2861/#2863/#2864/#2865 open, design ref #2859 draft-unmerged) and surveyed the composition stack: `services/module_registry.py` (#2552), `home_layouts.py` (#1048/#2554), `composition_modules.py`, `maistro.graph` (Node/GraphTemplate/node_types), POC YAML at `packages/maistro-canvas/frontend/server/templates/dragons_new_friend.yaml`.
- Implemented `packages/hive-conductor/backend/services/workspace_patterns.py`: versioned pattern schema (extra="forbid"), registry-backed validation (unknown packages / incompatible host versions / unknown widgets), import through module_registry → home_layouts.save_composition → canonical GraphTemplate, provenance+seed in a service-owned JsonStore (`workspace_patterns`), verified byte-stable export with drift refusal.
- Added `data/patterns/bookmaker.json` (5-step approval graph, Story→Style→Character→Storyboard→Pages, 5 human gates; POC YAML embedded verbatim as seed) and `tests/test_workspace_patterns.py` (27 tests) + inventory note with `inventory-delta: packages/hive-conductor/backend/tests: +27`.
- Ran: ruff check/format (clean), mypy CI-exact (1215 files, clean), full backend suite (5451 passed/125 skipped), suite inventory (21 suites ok), durable-table inventory (136 ok), vulture/radon/reachability/workspace-retirement ratchets with `RATCHET_BASE_REV=716bdc32bf...` (all unchanged/OK), compliance/execution-lifecycles/permission-matrix/api-route-contracts/cross-package-imports (OK). Committed as 310ffee06c.

## What worked
- Reusing each existing authority as-is: tests prove import writes only through `home_layouts.save_composition` and `GraphTemplateStore.put`; byte-stability is verified (`test_export_reproduces_the_imported_document_byte_for_byte` asserts equality both directions).
- The kind bridge (`composition_modules.DEFAULT_MODULE_BY_KIND`) resolved the two-identity-table problem (module_registry ids `core.*` vs hosted ids `design-surface`) without touching either table.
- BookMaker import refusing `UnknownPackage` against the real registry is both honest and exactly the AC's "schema rejects unknown packages" exercised for real.

## What didn't
- First `HomeRegion` construction with dotted module ids failed validation (`module 'core.design' is not a module id`): the layout store's `_MODULE_ID` regex forbids dots while the registry allows them; production bypasses this via `model_copy`. Switched to deriving the hosted identity per kind instead of bypassing validators.
- `GraphTemplate.metadata` is content-hashed: my initial `pattern@version` stamp made identical re-imports bump the version; removed the stamp so re-registration is idempotent.
- `check-suite-inventory.py` initially failed on `extensions/*` + `maistro-ext-harness` — a fresh-venv artifact; `uv sync --locked --extra dev` fixed collection (matches the M3-E doc's note).
- AC-4 (shell CSS tokens/geometry from #2859, visual regression) is unreachable: #2859 is an unmerged draft PR and the frontend shell work is outside this lane. Not attempted.

## What might work next
- Add the import/export routes (e.g. `POST /v1/workspaces/{id}/patterns/import`) once route-baseline ledgers are grantable; the service layer is ready.
- When #2863/#2864/#2865 register `catalog.books`/`commerce.fulfillment`/`canvas.studio` with representations named in `bookmaker.json` (product_form, wizard_step, catalog_picker, order_table, fulfillment_status, storyboard, composite_viewport, layer_panel, refine_panel — ids chosen from those issues' own widget lists), BookMaker import should succeed end-to-end; widen `REGION_KINDS` if those widgets need new kinds.
- Move the seed's durable home from the import record into #2863's ProductTemplate store when it exists.
- Hosted CI on a PR of this branch should pass test/lint/mypy/inventory/SAST; docker/e2e jobs unproven locally.
