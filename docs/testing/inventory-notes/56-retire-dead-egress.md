---
inventory-delta:
  packages/maistro-core/tests: -10
  packages/maistro-bootstrap/tests: -3
---
# Retire obsolete model egress

Eleven event handler/recipe tests for deleted conductor-chat behavior were
removed and one catalog/handler consistency test added. Four retired benchmark
CLI tests were replaced by a model-discovery regression test. Cache behavior
remains covered. The inventory update command timed out while collecting suites;
these deltas were counted from the test diff.
