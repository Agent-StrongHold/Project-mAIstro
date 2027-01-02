---
inventory-delta:
  packages/maistro-core/tests: +2
---
# 3338-forked-run-consumer

Added two tests: the recovery tick executes a forked Graph Run, and a fork
whose continuation write fails leaves no open child.
