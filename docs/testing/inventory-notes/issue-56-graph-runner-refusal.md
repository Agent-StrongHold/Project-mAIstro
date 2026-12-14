---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
---

# Graph runner refuses uncomposed model egress

One regression test pins refusal of the raw compatibility builder when the
canonical model composition is absent. Existing injected test builders remain
usable. The streaming failure assertion follows the existing safe projection.
