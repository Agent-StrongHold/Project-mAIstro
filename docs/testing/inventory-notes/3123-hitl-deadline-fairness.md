---
inventory-delta:
  packages/maistro-core/tests: +24
---
# #3123: fair HITL deadline discovery

Salvages the prior attempt's eight behavioral tests, each parametrized over
memory, SQLite and PostgreSQL continuation stores (24 collected cases).
Covers 32/3,200 rejected rows, tied deadlines, limit-one cursor progress,
restart of the projection wrapper, racing expiry ticks and non-consuming
delegation discovery. Initial validation: 16 passed, 8 PostgreSQL cases skipped
without a DSN; skipped cases are not acceptance evidence. Persistent canonical
Run restart and independently connected workers require further validation.
