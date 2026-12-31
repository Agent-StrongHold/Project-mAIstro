---
inventory-delta:
  packages/maistro-canvas/tests: +3
  packages/maistro-server/tests: +4
---
# cursor-canvas-durable-assets-8551-7ea3

- `tests/test_asset_instance_connect.py` (+1): a supplied store is the surface store.
- `tests/test_durable_asset_store.py` (+2): an unknown method is absent, and a committed definition is visible to a new store.
- `tests/api/test_canvas_durable_assets.py` (+3): default wiring does not mount process memory, a registered asset survives a new store on the same database, and a deployment without a database does not serve process memory.
- `tests/api/test_graph_hooks_api.py` (+1): image generation returns a queued Run before the provider finishes, then stores a versioned asset.
