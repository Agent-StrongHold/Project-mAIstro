---
inventory-delta:
  packages/maistro-core/tests: +8
---
# 3347-parked-recovery-event

Added three recovery-seam tests. One parks a recovered Attempt without announcing
it and requires the next recovery tick to publish the canonical event. One does
the same for a failed Attempt. The third heals a refused canonical append and
requires that same tick to publish the event, instead of a manual re-emit.
Four further cases cover the republish bounds: no publisher or a non-positive
limit, a tick that stops at its limit, a refused reconcile that leaves the
event absent, and a node that is not parked or has no Attempt. One more case
requires replay of a yielded Attempt to leave a resumed NodeRun running.
