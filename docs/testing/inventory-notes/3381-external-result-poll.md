---
inventory-delta:
  packages/maistro-server/tests: +2
---

# The server cadence polls remote and harness completions (#3381)

`packages/maistro-server/tests/test_canonical_execution_tick.py` adds two cases.
A parked remote wait is polled by the server cadence and the Graph finishes.
A Hive legacy remote wait stays parked, and the server cadence does not poll it.

No tests were removed and no skips were added.
