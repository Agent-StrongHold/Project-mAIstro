---
inventory-delta:
  packages/maistro-core/tests: +5
---

# Canonical Graph recovery review fences (#3384)

`packages/maistro-core/tests/orchestrator/waves/test_recovery_review_fences.py`
adds 5 cases: ordinary timer wakes do not count as crash recovery, a live
Attempt lease refuses before the recovery checkpoint, separate crash recoveries
keep distinct canonical event identities, and both background recovery seams
accept the versions the Run recorded.

No tests were removed and no skips were added.
