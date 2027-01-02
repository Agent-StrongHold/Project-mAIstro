---
inventory-delta:
  packages/maistro-server/tests: +2
---

# Server graph recovery leaves separately owned Runs queued (#3381)

`packages/maistro-server/tests/test_canonical_execution_tick.py` (+2) pins the
ownership fence on the server cadence: a multi-node schedule Graph that carries
`schedule_inputs` stays QUEUED, and an Evolve Graph stays QUEUED. Both tests
failed on `93a3791e9`, where the tick completed those Runs.

No tests were removed and no skips were added.
