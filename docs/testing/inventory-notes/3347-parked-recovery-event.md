---
inventory-delta:
  packages/maistro-core/tests: +3
---
# 3347-parked-recovery-event

Added three recovery-seam tests. One parks a recovered Attempt without announcing
it and requires the next recovery tick to publish the canonical event. One does
the same for a failed Attempt. The third heals a refused canonical append and
requires that same tick to publish the event, instead of a manual re-emit.
