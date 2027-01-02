---
inventory-delta:
  packages/maistro-canvas/tests: -280
  packages/maistro-server/tests: -40
---
# cursor-canvas-durable-assets-8551-7ea3

Durable asset and background-Run coverage added earlier on this branch:
- `tests/test_asset_instance_connect.py` (+1): a supplied store is the surface store.
- `tests/test_durable_asset_store.py` (+2): an unknown method is absent, and a committed definition is visible to a new store.
- `tests/test_generation_hook.py` (+2): a missing asset store or empty image bytes is refused, and replaying the same Run keeps the recorded revision.
- `tests/api/test_canvas_durable_assets.py` (+4): default wiring does not mount process memory, a registered asset survives a new store on the same database, an authorized caller retrieves the generated asset and bytes after a new wiring on the same database, and a deployment without a database does not serve process memory.
- `tests/api/test_graph_hooks_api.py` (+9): image generation returns a queued Run before the provider finishes, then stores a versioned asset; refused admissions map to 404, 422, 429, and 409; a background Run that cannot store the asset is logged and the missing store answers 503; cancelling an in-flight image Run leaves the Run cancelled and stores no asset, and a foreign caller cannot cancel it; a Run left queued after admission recovers once and a second recovery does not call the provider again.

Job-spine retirement then removed the generation-queue suites and the cases that only existed to drive them. Canvas collection fell by 283 from the earlier +5, and server collection fell by 42 from the earlier +11, because the executor, runner, worker, job-store, lease, and scope-postgres job tests are gone. Remaining route tests now prove the retired job paths answer 404, and the supported-path E2E stores blob bytes without a generation job.

- `tests/test_canvas_router_composition.py` (+3): the composition seam builds the transitional router, `/models` is empty without an image client, and a wired client returns its model list.
