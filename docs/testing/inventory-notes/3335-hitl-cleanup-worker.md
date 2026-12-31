---
inventory-delta:
  packages/maistro-core/tests: +8
  packages/maistro-server/tests: +6
---
# 3335-hitl-cleanup-worker

Cleanup worker expiry of overdue HITL pauses, the Container tick that
settles and announces them, and the server cadence that runs that tick
without an API call.
