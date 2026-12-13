# Attempt retrospective — lane L2863 (catalog package) with merged develop-side appendix

## What I tried — bullets, concrete: files touched, commands run, key decisions.
- Created new `maistro-catalog` package under `packages/maistro-catalog/` with full structure (pyproject.toml, README.md, src/, tests/, templates/, formats/)
- Implemented `ProductTemplate` protocol and Pydantic model with: typed variables (required/optional) with validation rules, wizard steps, compatible products, versioning, parent lineage
- Implemented `ProductFormat` protocol and Pydantic model with: physical specs (trim, bleed, binding, paper, color mode), page bounds, pricing (base, per-page, retail), active flag
- Added widget manifests for: product form, wizard step renderer, catalog picker
- Created YAML loader utilities for templates and formats
- Ported BookMaker's `dragons-new-friend.yaml` template and created format YAMLs (picture book, landscape, coloring standard/premium)
- Created non-book template `jungle_coloring.yaml` to prove package reusability
- Wrote 35 comprehensive tests covering all acceptance criteria
- Fixed mypy/ruff issues (complexity, imports, type annotations)
- Updated root pyproject.toml to include maistro-catalog in workspace, ruff src, mypy pythonpath, uv sources

## What worked — what held up, with the evidence you saw (commands/paths).
- All 35 maistro-catalog tests pass: `uv run pytest packages/maistro-catalog/tests -v` → 35 passed
- Mypy clean: `uv run mypy packages/maistro-catalog/src` → Success
- Ruff clean: `uv run ruff check packages/maistro-catalog` → All checks passed
- Existing test suites unaffected: maistro-core (19433 passed), maistro-canvas (613 passed), maistro-server (888 passed)
- BookMaker template loads correctly: `load_template_from_yaml("templates/dragons_new_friend.yaml")` returns valid ProductTemplate
- Non-book pattern works: `load_template_from_yaml("templates/jungle_coloring.yaml")` returns valid ProductTemplate with select/boolean variables
- Format calculations correct: print_cost, margin, spine_width, cover dimensions all verified

## What didn't — and why, with the exact error or symptom (quote it verbatim).
- Initial loader path resolution failed: `FileNotFoundError: [Errno 2] No such file or directory: '.../templates/templates/dragons_new_friend.yaml'` — fixed by detecting absolute paths and avoiding double-prefix
- ValidationRule field mapping: YAML uses `min`/`max` but model expects `min_value`/`max_value` — fixed in loader with field name mapping
- Validator received pre-constructed ValidationRule objects: `TypeError: validation must be a dict or None, got ValidationRule` — fixed validator to accept ValidationRule instances
- Complexity violations (C901): `_yaml_to_product_template` (11>10), `validate_input` (12>10), `_validate_value` (17>10) — fixed by extracting helper functions
- SIM102 nested if statements — fixed by combining conditions
- Verifier check-2.log: `3 files would be reformatted, 7971 files already formatted` (ruff format --check) — repair round pending

## What might work next — specific, actionable steps for a future attempt.
- Integrate maistro-catalog with hive-conductor UI for product form/wizard rendering
- Add SQLModel persistence layer for templates/formats (currently YAML-only)
- Extend widget manifests with additional capabilities (e.g., template inheritance UI)
- Add template inheritance resolution (parent_template_id → merge variables/wizard steps)
- Create catalog API endpoints in maistro-server for remote template/format management

## Historical appendix — develop-side retro merged from 78980f73d2 (lane L2826, pack-driven lanes)
Preserved from the develop-side commit merged into this branch; full text lives in git history at 78980f73d2.
- Reproduced execution after sandbox spawn refusal in `packages/maistro-core/tests/factory/test_pack_lanes.py`; fixed in `pack_lanes.py` by cancelling the created Run on spawn refusal and refusing dispatch without an active sandbox (CREATED → CANCELLED).
- CI-argument vulture scan at that head: 1196 reviewed identities → 1196 findings, zero unclassified.
