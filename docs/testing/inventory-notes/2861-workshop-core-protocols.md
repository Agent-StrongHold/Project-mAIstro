---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
  packages/maistro-core/tests: +116
---

# Workshop core protocols land with their conformance and consumer suites (#2861)

maistro-core gains 116 node IDs, in three groups that prove different things:

- **90 conformance nodes** (`tests/conformance/test_workshop_conformance.py`):
  the Workshop composition contract — 29 behavior checks over the six new
  protocols (`WorkspaceTemplateStore`, `WidgetRegistry`, `WorkspaceLayoutStore`,
  `CompositionRuntime`, `WorkspaceImporter`, `WorkspaceExporter`) — run
  unchanged against the in-memory references, a real aiosqlite file, and a real
  asyncpg pool. The PostgreSQL leg is the repo's honest-skip discipline: 29 of
  these nodes skip without `MAISTRO_TEST_DATABASE_URL` and are untested, not
  passing, exactly like the invocation/approval suites this one generalizes.
- **18 consumer nodes** (`tests/workshop/test_workshop_consumer.py`): the
  product flow end to end over real stores — manifest bytes inspected with the
  production pipeline, the registry populated from exactly the mounted
  manifests, an unknown widget resolving to the honest unavailable state, the
  Agent's compose refused on pinned space, and an import/export round trip
  asserted byte-stable.
- **8 manifest-pipeline nodes** (`tests/extensions/test_manifest_inspection.py`):
  the new optional `ui` contribution — closed host vocabulary, shared
  widget/view id namespace, unknown keys and empty blocks refused, and the
  snapshot digest anchoring what was declared.

hive-conductor gains 1 node: the vocabulary pin tying the manifest `ui` host
surfaces to `services.module_registry.HOSTS`, beside the two existing
anti-drift pins (region kinds, resource types) — one hosting contract (#2551),
two producers.

Not counted here: the two durable stores' own structural guards live inside the
conformance module above. PostgreSQL rows were verified green against a real
server during this change; the CI job without a service container records the
same nodes as skips.
