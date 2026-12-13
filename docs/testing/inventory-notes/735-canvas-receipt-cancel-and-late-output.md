---
inventory-delta:
  packages/maistro-canvas/tests: +8
---

# Canvas receipts follow canonical truth on cancel and late output (#735)

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->

Two receipt defects closed with eight cases in the Canvas suite; no other suite
moved.

**+4** in `packages/maistro-canvas/tests/test_canonical_executor_integration.py`
pin `cancel_job` onto canonical truth: a receipt still reading RUNNING while
its bound Run already COMPLETED (driven there by the real runner, then held
back in the lag window) must project DONE with its result paths, and one whose
Run was failed through `fail_job_execution` must project FAILED with the
canonical error. Before the fix both relabelled the receipt CANCELLED over
completed/failed canonical work. Two companion cases pin the guard rails the
adoption path needs: an uncorrelated receipt (compatibility path, no Run)
still cancels receipt-driven, and a job whose Run is still RUNNING mid-flight
cancels normally -- the Run receives the cancel and the receipt follows it,
not a fabricated terminal adoption.

**+4** in `packages/maistro-canvas/tests/test_canonical_execution.py` pin the
fenced-Attempt rule in `execute_stage`: output captured by an executor whose
Attempt was reclaimed (fenced CANCELLED while the Run stays RUNNING) mid-flight
must not be projected as the stage result, and an empty `reference.hero` list
from a fenced Attempt must not complete the Run. The race is constructed
deterministically -- the only double is the executor operation itself (it
returns provider output after announcing its return); the fence is the
adapter's real `_reclaim_recovered_attempt` writer, and in-memory store writes
never suspend the loop, so the interleaving is stable. Two further cases pin
`project_receipt`'s refusal contract directly: a receipt with no Run
correlation and a receipt whose Run is still QUEUED/RUNNING both answer None
with nothing written, so the caller keeps its own disposition.
