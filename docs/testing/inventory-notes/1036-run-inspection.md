---
inventory-delta:
  packages/maistro-core/tests: +3
  packages/maistro-server/tests: +8
---
# 1036-run-inspection

The Invocation store contract gains `list_for_run`, collected once on each
of the memory, SQLite, and PostgreSQL legs. The server suite gains the list,
Invocation-summary, and subscribe cases, including a terminal close and a
client that leaves while the Run is unchanged.
