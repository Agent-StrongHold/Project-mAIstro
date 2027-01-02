---
inventory-delta:
  packages/maistro-server/tests: +1
---

# The server cadence starts a queued Graph (#3381)

`packages/maistro-server/tests/test_canonical_execution_tick.py` adds one case.
The running cadence starts a queued multi-node Graph and the Run completes
without a test calling the tick.

No tests were removed and no skips were added.
