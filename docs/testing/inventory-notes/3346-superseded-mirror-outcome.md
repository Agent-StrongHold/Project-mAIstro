---
inventory-delta:
  packages/maistro-core/tests: +5
---
# 3346-superseded-mirror-outcome

Added five tests: the durable graph mirror and the store both refuse a
superseded Attempt's accepted outcome on the in-memory and SQLite stores,
and the mirror still commits the current Attempt.
