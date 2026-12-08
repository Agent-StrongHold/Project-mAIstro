---
inventory-delta:
  packages/maistro-core/tests: +7
---
# 2721-external-settlement-replicas

Issue #2721 ([M3][A8] Settle external interactions through durable canonical
graph continuation): prove one logical resolution and continuation for
external completions and human answers on a real multi-replica PostgreSQL
spine, and close the duplicate-settlement hole the proofs exposed.

## Production change

`packages/maistro-core/src/maistro/graph/durable_runs/stores.py` —
`_answerable_moment` now refuses a human answer when the node already has a
durable answer and no pause entry remains. The canonical settlement writes
the Graph continuation first and mirrors the spine second under a
process-local lock; across PG replicas a second answerer could read that
window (pause consumed on the continuation, spine still PAUSED) and the
legacy no-pause compatibility path accepted — and overwrote — the committed
answer, giving one pause two logical resolutions. The guard makes
consumption fail closed there; the reconcile sweep remains the repair for
the interrupted mirror. A malformed submission keeps its pause (a corrected
answer still settles), a re-paused later visit writes a fresh pause entry,
and legacy records with neither pause nor answer stay answerable.

## New tests

`packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`
(+6) — two replicas with independent pools, `PgRunStore` and
`PgGraphContinuationStore` over one migrated database (skipped without
`MAISTRO_TEST_PG_DSN`, like the sibling PG suites). Duplicate races are made
deterministic with an `asyncio.Barrier` in front of both replicas'
continuation writes, so both reads provably precede either write:

- Duplicate external delivery from two replicas: exactly one winner, the
  loser refused by the continuation version guard; one version advance, one
  answer, and the queued tick completes the Run exactly once.
- At-least-once redelivery on a peer replica replays idempotently; a
  conflicting payload is refused without touching the accepted result.
- Crash between the external-result continuation write and the spine mirror
  is repaired from committed rows alone by the peer's reconcile sweep, then
  continues to COMPLETED.
- Answer/cancel race across replicas persists exactly one winner
  (QUEUED-with-answer or CANCELLED-with-settlement-evidence), and the
  winning branch continues or stays terminal accordingly.
- Elapsed-deadline race across replicas: the late answer is refused by the
  durable deadline before any write; timeout settles deterministically.
- Regression: a second answer in the continuation-committed /
  spine-mirror-lost window is refused (`already has a durable answer`);
  reconcile repairs the mirror and the first answer survives. This test
  fails against the pre-guard code (verified by reversing the guard patch).

`packages/maistro-core/tests/graph/durable_runs/test_hitl_settlement.py`
(+1) — `test_second_answer_cannot_overwrite_committed_answer_evidence`:
backend-independent regression for the same guard at the durable-rule level
(mixed continuation/spine record refuses the second answer; legacy no-pause
no-answer record stays answerable). Also verified failing-before against the
pre-guard code.

## Validation

Against a live migrated PostgreSQL (dedicated `maistro_test_2721` database,
alembic head 075 at the candidate base):

- `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py` — 6 passed.
- `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/persistence/test_schedule_winner_crash.py packages/hive-conductor/backend/tests/test_hitl_door.py` — 967 passed, 4 xfailed (includes the postgres legs of the crash-reconciliation, HITL paused-index and due-scan suites).
- `pytest packages/maistro-core/tests/runs packages/maistro-core/tests/graph/nodes` — 2920 passed, 4 skipped.
- `ruff check .` and `ruff format --check .` — clean.