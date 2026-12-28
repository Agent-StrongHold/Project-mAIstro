---
inventory-delta:
  packages/maistro-core/tests: +52
  packages/maistro-canvas/tests: +40
  packages/maistro-server/tests: +16
---
# 94-graph-hooks-canvas-export

- `packages/maistro-core/tests`: 40 tests in `graph/test_hooks.py`, plus 12
  node composition and registration cases generated for the two new Canvas
  node kinds.
- `packages/maistro-canvas/tests`: 36 tests in `test_export_hook.py`, 3 in
  `test_pg_export_store.py`, and one net test in `test_publishing.py`.
- `packages/maistro-server/tests`: 16 tests in `api/test_graph_hooks_api.py`.
