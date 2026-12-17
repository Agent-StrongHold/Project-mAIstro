---
inventory-delta:
  packages/hive-conductor/backend/tests: +2
---

# 2555 Widget expanded and inspector presentation modes

Adds expanded and inspector widget presentation representations to the shared
Workshop composition runtime (#2555):

- `packages/hive-conductor/backend/tests/test_composition_runtime.py` (+1):
  `test_expanded_and_inspector_representations_resolve_and_persist` verifies
  that `composition_modules.REPRESENTATIONS` advertises `compact`, `expanded`,
  and `inspector`, that `add_region` and `configure_region` persist and preserve
  representations, and that unsupported representations (`dialog`, `editor`)
  continue to fail closed.
- `packages/hive-conductor/backend/tests/test_project_composition_routes.py` (+1):
  `test_home_and_project_routes_persist_expanded_and_inspector_representations`
  verifies Home and Project composition routes advertise and persist `expanded`
  and `inspector` modes and return HTTP 422 for unsupported representations.
