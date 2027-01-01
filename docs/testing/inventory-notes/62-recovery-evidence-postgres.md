---
inventory-delta:
  packages/maistro-core/tests: +10
---

# Kill-recovery evidence pack on SQLite and PostgreSQL (#62)

`packages/maistro-core/tests/runs/test_recovery_evidence_pack.py` now runs the
five recovery scenarios on the shared spine fixture. The in-memory cases stay.
SQLite and PostgreSQL add ten cases: kill-mid-attempt, dual-worker fence,
replayed recovery event id, mixed-queue restart, and crash-loop replay.

The crash-loop case records `RECOVERED` through `recover_orphaned_attempt`
instead of a private in-memory write, because a generic attempt transition
cannot stamp that cause.

No tests were removed and no skips were added.
