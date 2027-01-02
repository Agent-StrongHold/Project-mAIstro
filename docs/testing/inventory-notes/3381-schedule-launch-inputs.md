---
inventory-delta:
  packages/maistro-core/tests: +5
---

# Schedule launch inputs on queued Graph recovery (#3381)

`packages/maistro-core/tests/graph/durable_runs/test_schedule_launch_inputs.py`
adds five cases: schedule inputs become the launch state, a non-object payload
is refused, a matching snapshot is kept, a disagreeing snapshot is refused, and
queued recovery completes the Graph with the admitted marker.

No tests were removed and no skips were added.
