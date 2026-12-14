---
inventory-delta:
  tests/: +10
---

# #459 golden manifest loading and real product observations

Adds one manifest loader regression test, four Builders capture checks, three
scheduler-decision capture checks, and two integration checks for inspection
and scheduler admission. The seven golden checks pass real observations to the
existing matcher and compare them with separately recorded captures. The
remaining v2 fixture and aggregate work is not complete.
