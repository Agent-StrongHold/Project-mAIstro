---
inventory-delta:
  packages/maistro-server/tests: +1
---

# A pause-state read failure skips the worker tick (#3381)

`packages/maistro-server/tests/api/test_system_workers.py` adds one case. When
the pause state cannot be read, the Events and Recovery ticks return without
running and without raising, so the cadence can retry on the next interval.

No tests were removed and no skips were added.
