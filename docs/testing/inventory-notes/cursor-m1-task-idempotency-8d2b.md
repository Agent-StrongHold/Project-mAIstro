---
inventory-delta:
  packages/maistro-core/tests: 3
---
# cursor-m1-task-idempotency-8d2b

Added three tests for #3349: a successor's admitted row is refused on reread,
a stale takeover cannot replace the successor's fingerprint, and shared cancel
refuses when the admitter cannot cancel the Run.
