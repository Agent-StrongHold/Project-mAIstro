---
inventory-delta:
  packages/maistro-core/tests: +12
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
(+1, strict xfail) — AC3 gap reproduction, later **superseded by the fix in
the next section** (the same test now passes unmarked, plus two companions).
When recorded, the strong form of "independent branches proceed" (an
independent compute branch completing beside an externally paused sibling in
one frontier) was not reachable: the canonical pause checkpoint shrinks
`active_node_ids` to paused-only without committing the completed sibling,
violating the latest-TraversalCommit-frontier invariant
(`graph/durable_runs/types.py`) and raising a ValidationError. Reproduced on
InMemory and PG alike. The uniform-pause frontier (`test_frontier_hitl.py`)
and the all-compute concurrent fan-out (`test_frontier_execution.py`) remain
the other reachable AC3 evidence at this SHA.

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

## Repair round 2 (AC3 mixed-frontier fix: independent branches proceed)

The deep-review block on the AC3 gap was resolved in the authoritative fold
itself — the dedicated change the xfail note called for, not a
settlement-seam workaround.

Production change:

- `packages/maistro-core/src/maistro/graph/durable_runs/authoritative_fold.py`
  — new `_commit_parked_frontier`: when one frontier member completes while
  a sibling parks on an external interaction, the completed subset is
  accepted and committed in the *same* durable checkpoint that parks the
  paused members. One `TraversalCommit` whose resulting frontier is the
  parked frontier (routed successors deferred until the pause settles),
  built with `TraversalCommit.from_transition` over the exact pre-fold state
  and bridged through a `TraversalCheckpoint` when a recovery claim
  intervened — the same chain contract as an advancing commit, so
  settlement/resume walks link onto it without a second authority.
- `packages/maistro-core/src/maistro/graph/durable_runs/executor.py` — the
  parked-state construction (`_paused_frontier_state`) is extracted from
  `_checkpoint_paused_frontier` so the pure-pause path and the new mixed
  path build one parked-state contract; the pure-pause path (uniform pause,
  every frontier member parking) is byte-for-byte the same behavior.

`test_mixed_frontier_independence.py` is now three positive proofs on the
real durable executor (`run_durable_graph` /
`store.submit_external_result` / `resume_durable_graph`):

- `test_independent_compute_branch_proceeds_beside_an_external_pause` — the
  former strict-xfail reproduction, unmarked: run parks WAITING, the compute
  sibling is durably COMPLETED with an accepted outcome and its own
  TraversalCommit whose resulting frontier is the parked frontier. The
  pre-fix failure is the recorded strict-xfail run at 968c560 (same
  assertions, ValidationError from the latest-commit-frontier invariant);
  post-fix it XPASSed under the strict marker before the marker was removed.
- `test_settled_external_pause_continues_mixed_frontier_to_completion` —
  settlement through the canonical seam continues the mixed run to
  COMPLETED exactly once; the parked commit keeps its identity and the
  chain grows through it without rewriting history. Pre-fix this test
  cannot pass for a stronger reason: the run never reached WAITING (it
  FAILED at the mixed fold), so no settlement was possible.
- `test_mixed_frontier_fanin_defers_until_pause_settles` — a fan-in fed by
  both branches defers while one branch parks (no join NodeRun exists yet)
  and executes exactly once after settlement, with both branches' outputs
  (`answered+computed`) — the completed branch's committed result survives
  the park and reaches the join.

Known residual (pre-existing, out of scope for the settlement seam): a
*retryable* failure mixed with a pause in one frontier (`_fold_failures`,
`authoritative_fold.py`) re-queues the retry without parking the paused
sibling — the paused node's pause entry is lost from the resulting durable
state. End states (probed):

- Without fan-in: the run gets stuck (`active_node_ids=()`, `pauses={}`)
  after retries exhaust; terminalization raises `ValueError('cannot
  terminalize a Graph Run while logical frontier work is owed')` at
  `executor.py` because the deferred frontier still reports work owed from
  the lost paused sibling's routed successors.
- With fan-in: the exhausted-failure path terminalizes the Run (FAILED)
  and the fan-in/join nodes are CANCELLED; the paused sibling has no pause
  entry and is not visibly settled.

A retry requires an explicit node retries policy (`max_attempts > 1`,
gated by `_visit_budget` at `executor.py:596`); no shipped policy sets
this, so the corner is policy-gated. Recorded here so the work is not
lost. Scoped out as before: typed external-interaction response + signed
assurance (slices 1-2, #2705/#2706/#2712 open); atomic-settlement
posture remains the ADR-082826-d9f5 continuation-first + spine-mirror +
reconcile-backstop design.

Validation (live migrated PostgreSQL, dedicated pgvector/pg18 container,
alembic head 075):

- `pytest test_pg_external_settlement_replicas.py test_hitl_settlement.py
  test_mixed_frontier_independence.py` (PG DSN set) — 96 passed, 0 skipped.
- `pytest packages/maistro-core/tests/graph/durable_runs
  packages/maistro-core/tests/persistence/test_schedule_winner_crash.py`
  (PG DSN set) — 942 passed, 4 xfailed, 0 skipped.
- `pytest packages/maistro-core/tests/runs
  packages/hive-conductor/backend/tests/test_hitl_door.py` (PG DSN set) —
  2146 passed, 4 skipped.
- `ruff check .` / `ruff format --check .` — clean; `mypy --strict
  packages/maistro-core/src` — Success (882 files); vulture gate exit 0
  (1201 identities, no ledger amendment needed).

## Repair round 3 (known-residual end-state documentation)

Documentation-only repair addressing the prior verifier finding that the
known residual's end state was omitted. No production or test code changed.

The known residual section above now documents both probed end states
(with-fan-in and without-fan-in) for the retryable-failure-mixed-with-pause
corner case in `_fold_failures`, with exact file:line references to the
`ValueError('cannot terminalize …')` at `executor.py:1341` and the
`_visit_budget` gate at `executor.py:596`.

Validation (live migrated PostgreSQL `maistro_test_2721`, pgvector/pg18
container, alembic head 075):

- `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py` — 8 passed.
- `pytest packages/maistro-core/tests/graph/durable_runs/test_hitl_settlement.py test_mixed_frontier_independence.py` — 88 passed.
- `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/persistence/test_schedule_winner_crash.py` — 942 passed, 4 xfailed.
- `pytest packages/maistro-core/tests/runs` — 2118 passed, 4 skipped.
- `pytest packages/hive-conductor/backend/tests/test_hitl_door.py` — 28 passed.
- `ruff check .` / `ruff format --check .` — clean.
- `scripts/check-vulture-baseline.py` — 1201 identities, exit 0.
- `scripts/check-suite-inventory.py` — 21 suite(s) match, 39879 unique.
- `scripts/check-backlog-consistency.py` — OK.
