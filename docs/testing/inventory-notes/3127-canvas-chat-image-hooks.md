---
inventory-delta:
  packages/maistro-core/tests: +12
  packages/maistro-canvas/tests: +10
  packages/maistro-server/tests: +1
---
# 3127-canvas-chat-image-hooks

- `packages/maistro-core/tests`: 12 node composition and registration cases
  generated for the new `canvas.chat` and `canvas.image` node kinds.
- `packages/maistro-canvas/tests`: 10 tests in `test_generation_hook.py`.
  The two added tests cover explicit Binding selection, image Binding reuse,
  sync prompt scans, structured chat content, and missing image bytes.
- `packages/maistro-server/tests`: 1 test in `api/test_graph_hooks_api.py`
  covering the `/v2/canvas/chat` and `/v2/canvas/image` routes.
