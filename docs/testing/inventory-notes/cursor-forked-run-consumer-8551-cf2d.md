---
inventory-delta:
  packages/maistro-core/tests: +6
---
# cursor-forked-run-consumer-8551-cf2d

Added six recovery tests: a forked Graph Run is executed by the recovery
tick, a cancelled parent cancels a partial fork, a fork whose continuation
write fails leaves no open child, a no-op recovery page does not spend
the repair budget on the extra fork listing, a continuation collision
keeps the child, and a due forked wait is resumed by the same tick.
