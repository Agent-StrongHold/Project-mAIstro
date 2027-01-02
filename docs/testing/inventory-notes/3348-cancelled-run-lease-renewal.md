---
inventory-delta:
  packages/maistro-core/tests: +4
---
# 3348-cancelled-run-lease-renewal

Added four tests: lease renewal stops after the Run is cancelled, and still
extends a live Run, on the in-memory and SQLite stores.
