---
inventory-delta:
  packages/maistro-core/tests: +21
  packages/maistro-server/tests: +9
---
# 3336-interrupted-run-retry

Interrupted-Run retry decisions, the Container tick that applies them, the
server recovery cadence that runs that tick after the lease sweep, and the
explicit retry route.
