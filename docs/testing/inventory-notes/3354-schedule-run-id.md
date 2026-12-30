---
inventory-delta:
  packages/maistro-core/tests: +2
---
# 3354-schedule-run-id

Two cases check that task and schedule execution bind `run_id` on the log
context of a claimed Attempt.
