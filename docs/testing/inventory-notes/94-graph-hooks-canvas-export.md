---
inventory-delta:
  packages/maistro-core/tests: +53
  packages/maistro-canvas/tests: +41
  packages/maistro-server/tests: +16
---
# 94-graph-hooks-canvas-export

- `packages/maistro-core/tests`: 41 tests in `graph/test_hooks.py`, plus 12
  node composition and registration cases generated for the two new Canvas
  node kinds. The extra hook test refuses a candidate whose nodes are not
  reachable from the entry node.
- `packages/maistro-canvas/tests`: 37 tests in `test_export_hook.py`, 3 in
  `test_pg_export_store.py`, and one net test in `test_publishing.py`. The
  extra export test resumes a one-step graph after an approval pause and an
  intervening edit.
- `packages/maistro-server/tests`: 16 tests in `api/test_graph_hooks_api.py`.
