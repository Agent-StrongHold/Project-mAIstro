---
inventory-delta:
  packages/maistro-core/tests: +3
---

# 41 — defect A: the bind's bound-row replay must be fenced to the caller's own generation

Three `tests/tasks` node IDs pin #41 defect A, certified by closed #1845:
in a claim-lease takeover between claim and bind, a superseded owner that
walks up with its ORIGINAL ticket must lose cleanly — the successor commits
exactly one Run — instead of receiving the successor's binding as a replay.

`packages/maistro-core/tests/tasks/test_pg_admission_takeover_between_claim_and_bind.py`
follows `test_pg_admission_atomicity_live`'s production-only composition over
one Workspace (`PgTaskIdempotencyStore`, `TaskRunAdmitter.prepare_run`,
`PgRunStore.insert_prepared_run`, `PgRootAdmissionCoordinator` on the shared
pool). No sleeps and no coordinator mocks: worker A wins `Claimed(token_A)`
through the real store and pauses; A's pending lease lapses by claiming with
a later `now` (exactly the clock the queue hands the store); B — a retry of
the same submission — takes the row over through the real takeover SQL and
binds B's Run in the joint commit; A then binds with its original ticket.

- `test_late_owner_after_takeover_loses_cleanly` — the contract: A's late
  bind answers `AdmissionRowReplaced` (or raises), never a bound-row replay
  of B's Run; A retains its original ticket with no receipt, and B's row
  names exactly one canonical Run.
- `test_late_owner_of_own_bound_generation_replays_own_run` — the control:
  a row bound by A's own generation still replays honestly as
  `AdmissionAlreadyBound` with A's Run, and still exactly one Run exists.

The third node ID lives where the coverage gate measures PG-live task
  admission: `test_pg_admission_atomicity_live.py` gains
  `test_a_late_owner_of_a_superseded_bound_row_loses_cleanly`, the same
  takeover shape (real claim store, real takeover SQL, coordinator bind)
  asserting `AdmissionRowReplaced` names the successor's binding and exactly
  one canonical Run — the branch the `coverage (PostgreSQL)` producer's
  atomicity-live selection scores, so the diff-coverage gate sees the fence
  exercised where it runs (the takeover file's PG legs skip in the
  no-services producer and are not in that producer's selection).

Reproduced first against `pg_admission._bind_locked` as shipped: the bound
branch answered `AdmissionAlreadyBound` for ANY bound row before the
generation fence ran, so the failing line was the assertion naming defect A
(`1 failed, 1 passed`). After the fix — the bound branch replays only when
`_own_committed_row` matches the caller's ticket, else `AdmissionRowReplaced`,
the queue's documented re-claim path — the file passes
(`2 passed`), with the unbound-row behavior and `IdempotencyKeyMismatch`
ordering unchanged. Live PostgreSQL only, via the disposable
migrated-server harness; collection reconciles the ledger
(20831 expected + 3).
