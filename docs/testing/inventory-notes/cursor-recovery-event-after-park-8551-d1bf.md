---
inventory-delta:
  packages/maistro-core/tests: +6
---
# cursor-recovery-event-after-park-8551-d1bf

Added six recovery-seam tests: parked re-announce stays quiet without a
publisher or budget, stops when the tick budget is spent, records an event
that already landed, skips a refused disposition, ignores a NodeRun that is
not waiting, and skips a receipt when the lookup cannot record provenance.
