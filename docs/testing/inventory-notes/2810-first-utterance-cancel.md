---
inventory-delta:
  packages/hive-conductor/backend/tests: +0
---

The Node transport suite adds one regression outside pytest: the first VAD
speech event must not cancel a nonexistent reply. A later barge-in cancels an
active readback exactly once. The test observes outgoing WebSocket frames.
