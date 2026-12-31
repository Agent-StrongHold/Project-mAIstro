---
inventory-delta:
  packages/maistro-core/tests: +1
---
# 3347-recovery-event-after-park

Added one test: a recovery announcement that fails after the Run is parked is
persisted by the next recovery tick, and a later tick does not emit it again.
