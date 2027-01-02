---
inventory-delta:
  packages/maistro-core/tests: +3
---

# Concurrent recovery reclaim (#3381)

`packages/maistro-core/tests/runs/test_concurrent_reclaim.py` adds one case on
each spine backend. Two reclaim sweeps run together, and each expired Attempt
is returned once. PostgreSQL uses a second pool so the two sweeps are separate
replicas.

No tests were removed and no skips were added.
