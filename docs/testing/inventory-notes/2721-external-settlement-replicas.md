---
inventory-delta:
  packages/maistro-core/tests: +10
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

## Repair round (AC5 evidence + AC3 gap reproduction)

Independent verification confirmed the duplicate-settlement guard and the
AC1/AC2/AC4 proofs above, and flagged two acceptance gaps. This round adds
executable evidence for the reachable AC5 seam and records the AC3 gap.

`packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`
(+2) — real-PG, two replicas:

- `test_request_change_invalidates_stale_external_approval` (AC5): a node
  parks dispatch receipt `h-1`; its poll timer re-enters it and it
  re-dispatches, persisting receipt `h-2` in place of `h-1`. A completion
  bound to the superseded `h-1` receipt is refused on a peer replica without
  touching the pause, version, or answer evidence; only the current request's
  `h-2` completion settles and continues exactly once. Exercises the
  previously untested `_require_external_receipt` request-binding guard
  (`graph/durable_runs/stores.py:406`).
- `test_forged_receipt_refused_on_peer_replica` (AC5 negative): a completion
  whose receipt does not match the persisted dispatch is refused on a peer
  replica that never saw the park; the matching receipt then settles.

Both fail when `_require_external_receipt` is no-op'd (verified via a /tmp
pytest plugin), so they are non-vacuous proofs of the guard, not fixtures
that pin the accepted value.

`packages/maistro-core/tests/graph/durable_runs/test_mixed_frontier_independence.py`
(+1, strict xfail) — AC3 confirmed gap reproduction. The strong form of
"independent branches proceed" (an independent compute branch completing
beside an externally paused sibling in one frontier) is not reachable: the
canonical pause checkpoint shrinks `active_node_ids` to paused-only without
committing the completed sibling, violating the latest-TraversalCommit-
frontier invariant (`graph/durable_runs/types.py:222-226`) and raising a
ValidationError. Reproduced on InMemory and PG alike. Kept as a strict xfail
so the gap stays executable evidence; the fix is a dedicated authoritative-
fold change (commit the completed subset with `resulting_frontier` = the
paused frontier), recorded for deep review rather than performed as a
settlement-seam repair. The uniform-pause frontier (`test_frontier_hitl.py`)
and the all-compute concurrent fan-out (`test_frontier_execution.py`) remain
the reachable AC3 evidence at this SHA.

Scoped out of this round (dependency-blocked, not settlement-seam repairs):
the typed external-interaction response + signed-assurance contract belongs
to slices 1-2 (#2705 / #2706 / #2712, open); #2721 consumes those contracts
and must not implement a parallel contract or widen scope. Atomic
settlement/outbox remains the landed continuation-first + spine-mirror +
reconcile-backstop design (ADR-082826-d9f5), whose one-logical-resolution
guarantee is proven by the AC1 crash-window suite above.

Validation (live migrated PostgreSQL `maistro_test_2721`, alembic 075):

- `pytest test_pg_external_settlement_replicas.py test_hitl_settlement.py` —
  93 passed, 0 skipped (all 8 replica tests executed).
- `pytest test_mixed_frontier_independence.py` — 1 xfailed (documented gap).
- Negative proof: receipt guard no-op'd → the 2 new AC5 tests fail.
