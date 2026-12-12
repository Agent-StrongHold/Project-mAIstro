---
inventory-delta:
  packages/maistro-canvas/tests: +4
---

# Canvas receipts follow canonical truth on cancel and late output (#735)

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->

Two receipt defects closed with four cases in the Canvas suite; no other suite
moved.

**+2** in `packages/maistro-canvas/tests/test_canonical_executor_integration.py`
pin `cancel_job` onto canonical truth: a receipt still reading RUNNING while
its bound Run already COMPLETED (driven there by the real runner, then held
back in the lag window) must project DONE with its result paths, and one whose
Run was failed through `fail_job_execution` must project FAILED with the
canonical error. Before the fix both relabelled the receipt CANCELLED over
completed/failed canonical work.

**+2** in `packages/maistro-canvas/tests/test_canonical_execution.py` pin the
fenced-Attempt rule in `execute_stage`: output captured by an executor whose
Attempt was reclaimed (fenced CANCELLED while the Run stays RUNNING) mid-flight
must not be projected as the stage result, and an empty `reference.hero` list
from a fenced Attempt must not complete the Run. The race is constructed
deterministically — the only double is the executor operation itself (it
returns provider output after announcing its return); the fence is the
adapter's real `_reclaim_recovered_attempt` writer, and in-memory store writes
never suspend the loop, so the interleaving is stable.
