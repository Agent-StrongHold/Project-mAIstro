---
inventory-delta:
  packages/maistro-core/tests: +17
  packages/maistro-server/tests: +6
---
# 3336-interrupted-run-retry

Interrupted-Run retry decisions, the Container tick that applies them, the
server recovery cadence that runs that tick after the lease sweep, and the
explicit retry route.
