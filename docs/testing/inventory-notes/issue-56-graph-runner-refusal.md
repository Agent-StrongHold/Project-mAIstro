---
inventory-delta:
  packages/hive-conductor/backend/tests: 0
---

# Graph runner refuses uncomposed model egress

The original regression test was removed by the fleet integration commit
64227ef858. Replacement graph-refusal coverage is counted separately in the
invocation-scope migration note. The streaming failure assertion follows the
existing safe projection.
