---
inventory-delta:
  packages/maistro-server/tests: +3
---

# Execution cadence honors System worker pause (#3381)

`packages/maistro-server/tests/api/test_system_workers.py` adds three tests: a
paused Dispatch worker does not start admitted Runs, resume parked Runs, or
wake due Graphs; a paused Recovery worker does not poll remote results or
recover crashed Graphs; and a paused Cleanup worker does not compensate
stranded chat admissions. The other halves still run.

No tests were removed and no skips were added.
