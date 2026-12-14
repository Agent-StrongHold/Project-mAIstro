---
inventory-delta:
  tests: +2
  packages/maistro-core/tests: +6
---

# Invocation scope migration

Two parametrized cases exercise the scope constraint, existing-row default,
logical-effect uniqueness, and migration up/down on SQLite and PostgreSQL.
Six core cases cover node wire compatibility, run round-trip, and invalid identities.
