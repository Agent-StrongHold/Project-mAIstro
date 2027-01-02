---
inventory-delta:
  packages/maistro-core/tests: +1
---
# 3347-purged-recovery-event

Added one test: a recovery event removed by retention is not announced again
while the parked Run is still waiting.
