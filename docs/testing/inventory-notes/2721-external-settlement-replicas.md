---
inventory-delta:
  packages/maistro-core/tests: +19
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

Known residual (pre-existing at this round, **closed by repair round 4**
below): a *retryable* failure mixed with a pause in one frontier
(`_fold_failures`, `authoritative_fold.py`) re-queued the retry without
parking the paused sibling — the paused node's pause entry was lost from
the resulting durable state. End states (probed):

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

## Repair round 3 (known-residual end-state documentation, SUPERSEDED)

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

### Correction (repair round 4)

Three claims in the round-3 section above did not reproduce and are superseded
by the probed record in the round-4 section. They are kept here, marked, rather
than deleted because they are the audit trail for why the corner was reopened:

- "With fan-in: the exhausted-failure path terminalizes the Run (FAILED) and
  the fan-in/join nodes are CANCELLED" — **wrong**. The join is not cancelled;
  it is committed **COMPLETED with the parked branch's output absent** (probed:
  `{'text': '+retried-ok'}`), and no shape cancelled it.
- Fan-in presence is **not** the discriminator between the two end states: in
  both shapes the walk raised `ValueError: cannot terminalize a Graph Run while
  logical frontier work is owed` (`executor.py:1341`) and the last persisted
  record was `run.status=running`, `active_node_ids=()`, `pauses={}` with the
  parked NodeRun left open (`waiting`) — a stranded Run, not a terminal one.
- "**no shipped policy sets this**" (`max_attempts > 1`) — **false**.
  `packages/maistro-core/src/maistro/orchestrator/master.py:379` and
  `:440` ship `policies={"max_attempts": self._max_attempts,
  "continue_on_failure": True}` (`_max_attempts = min(max_retries + 1,
  MAX_NODE_VISITS)`, 3 by default), and
  `packages/maistro-design/src/maistro_design/creative_graph.py:229` ships
  `policies={"max_attempts": 3}`. The corner was policy- and graph-gated, not
  unreachable: `max_attempts` and pause behavior are both graph-authored inputs
  to the one fold, so any registered graph can mix them (the two shipped
  templates above contain no pausing node kind today).

## Repair round 4 (close the mixed retry+pause residual)

Production change — one fold, no new authority:

- `packages/maistro-core/src/maistro/graph/durable_runs/authoritative_fold.py`
  — `_fold_failures` (line 433) now receives the frontier's `paused` members
  (line 597) and does two things with them: includes them in
  `_partition_ready_targets`' live roots (line 477) so a fan-in fed by a parked
  predecessor stays deferred instead of running on partial evidence, and
  commits the fold through the existing `_commit_parked_frontier` (lines
  480-488) instead of `_checkpoint_advancement`, which pops `pause`/`pauses`.
  Retries therefore defer behind the parked interaction exactly as routed
  successors already did: one durable `TraversalCommit` whose resulting
  frontier is the parked frontier, `deferred_frontier` carrying the retry.
  The exhausted-failure branch is untouched — the canonical all-or-nothing
  retry rule (#573) still terminalizes the Run.

`test_mixed_frontier_independence.py` (+5, all five verified to fail against
the pre-fix fold and against two single-half mutations):

- `test_retryable_failure_beside_external_pause_keeps_the_pause_settleable` —
  the run parks WAITING with the pause entry durable, the failed visit kept as
  evidence, the retry deferred; settlement then continues it to COMPLETED with
  the retried branch executed exactly once.
- `test_retry_success_beside_pause_fanin_joins_once_with_both_outputs` — no
  join NodeRun exists while one predecessor parks and the other owes a retry;
  after settlement the join runs once with both real outputs.
- `test_completed_and_retryable_siblings_both_survive_a_parked_member` — the
  full three-way fold: the independent sibling's acceptance is the parking
  commit's source, the pause survives, the retry defers, and nothing re-runs.
- `test_retry_fold_defers_a_fanin_whose_other_predecessor_is_parked` — pins the
  partition-roots half: without the parked member in the live roots the fan-in
  is scheduled with its output absent.
- `test_exhausted_retry_beside_pause_fails_the_run_only_after_settlement` — the
  boundary: an exhausted budget still fails the Run, but only after the
  interaction settled (the parked branch's NodeRun COMPLETED with its accepted
  outcome).

`test_pg_external_settlement_replicas.py` (+1) —
`test_sibling_retry_keeps_the_parked_pause_durable_across_replicas`: the same
fold on the real PG canonical store, read back on a peer replica that never saw
the write — pause entry, `deferred_frontier`, and the parking
`TraversalCommit` are durable rows; the peer settles the interaction, its own
`recover_queued_graph_runs` sweep runs the deferred retry once and completes the
Run (one accepted outcome, no leftover `pauses`/`deferred_frontier`). This is
also the "no worker held waiting" leg for the mixed shape: the walk that parked
returned control, and a different process finished the Run. It fails pre-fix
with `ValueError: cannot terminalize a Graph Run while logical frontier work is
owed` (`executor.py:1341`).

Remaining residual (probed, deliberately not changed): when the failure is
*already exhausted* in the fold that would park (budget spent in the same
frontier), `_fold_failures` still routes to `_mark_failed` — the canonical
all-or-nothing retry rule — and end state is `run=failed` with the parked
sibling's NodeRun settled `cancelled` ("cancelled because its Run
terminalized as failed") and `pauses={}`; a later delivery is refused
(`is not parked for an external result`). Nothing is left open or stranded
there. What is *not* done is cancelling the outstanding external request
itself: that belongs to the typed external-interaction response contract of
slices 1-2 (#2705/#2706/#2712, open), and inventing a second settlement path
here would be exactly the parallel authority this issue forbids.

Follow-up hazard recorded, deliberately not changed in this round: a second,
never-called `_fold_failures` still sits at
`packages/maistro-core/src/maistro/graph/durable_runs/executor.py:664` with the
pre-fix shape (it re-queues failures through `_checkpoint_next_frontier`, which
pops `pause`/`pauses`). Nothing imports it — `fold_authoritative_frontier` is the
single logical boundary and `attempt_executor.py:671` is its only caller — so the
defect above never lived there, but a second spelling of the retry fold is the
divergence hazard `first_exhausted_failure`'s own docstring names (#44). Vulture
cannot see it because the *name* is used by the live function in the sibling
module. Deleting it is a one-line-risk cleanup for a dedicated pass, not a
settlement-seam repair, so it is left here as evidence rather than bundled.

Negative/mutation evidence (`/tmp/neg2721`, pytest plugins that patch
`authoritative_fold._fold_failures` at configure time):

- pre-fix fold (both halves reverted): the 5 in-memory tests and the PG test
  fail; the other 8 PG replica tests still pass.
- park-branch absent (`_checkpoint_advancement` kept): the same 5 fail.
- partition-roots half absent: `test_retry_fold_defers_a_fanin_...` fails.

Re-verified (not assumed) that the earlier rounds' guard proofs still hold at
this SHA, with `/tmp/neg2721` plugins neutralizing each guard in turn:

- `stores._require_external_receipt` no-op'd (stores.py:406) — exactly the 2
  AC5 tests fail (`test_request_change_invalidates_stale_external_approval`,
  `test_forged_receipt_refused_on_peer_replica`); the other 7 pass.
- The `stores._answerable_moment` duplicate-answer refusal removed
  (stores.py:222) — exactly the 2 one-logical-resolution regressions fail
  (`test_second_answer_in_the_mirror_crash_window_cannot_overwrite`,
  `test_second_answer_cannot_overwrite_committed_answer_evidence`); the other
  92 pass.

Validation (live migrated PostgreSQL `maistro_test_2721`, pgvector/pg18
container, alembic head 075):

- `pytest packages/maistro-core/tests/graph/durable_runs/test_mixed_frontier_independence.py` — 8 passed.
- `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py` (PG DSN set) — 9 passed, 0 skipped.
- `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/runs` (PG DSN set) — 3062 passed, 4 skipped, 4 xfailed.
- `pytest packages/maistro-core/tests/graph` (PG DSN set) — 2668 passed, 1 skipped, 4 xfailed.
- `pytest packages/maistro-core/tests/persistence/test_schedule_winner_crash.py packages/maistro-core/tests/graph/nodes` (PG DSN set) — 808 passed.
- `pytest packages/maistro-design/tests packages/hive-conductor/backend/tests/test_hitl_door.py` (PG DSN set) — 800 passed, 1 skipped.
- `pytest packages/maistro-core/tests/fitness packages/maistro-core/tests/extensions packages/maistro-core/tests/capabilities packages/maistro-core/tests/builders` — 2486 passed, 6 skipped, 1 xfailed (the other suites that call the durable executor).
- `pytest packages/hive-conductor/backend/tests` — 5110 passed, 39 skipped. `pytest tests/` — 7221 passed, 130 skipped, plus one **environmental** failure: `test_every_quality_json_state_surface_is_classified_once` reports `unclassified quality state: quality/ac-state.json`, a gitignored file `scripts/check-ac-state.py` generates on every run (`discover_quality_json` rglobs the filesystem, not git). Hiding that file makes the test pass and it is restored byte-identical; the file predates this change and CI generates it in the separate `quality-ac-state` job.
- Determinism: `test_pg_external_settlement_replicas.py` run 3x consecutively (PG DSN set) — 9 passed each time.
- `ruff check` / `ruff format --check` on the touched paths — clean.
- `mypy --strict packages/maistro-core/src/maistro/graph` — Success (89 files). The repo-wide run reports one unrelated `import-not-found` for `maistro_bootstrap.cli` (`packages/maistro-core/src/maistro/cli/_install.py:20`) because this worktree's venv has no `--extra bootstrap`; `--all-extras` is what CI installs.
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` — exit 0, 1201 reviewed identities → 1201 findings, no ledger amendment.
- `scripts/check-suite-inventory.py` — recorded delta bumped to +18 for `packages/maistro-core/tests` (6 net-new node IDs this round: 5 in `test_mixed_frontier_independence.py`, 1 in `test_pg_external_settlement_replicas.py`; 39885 unique, all suites ok).

## Repair round 5 (independent re-verification at the merged head + HITL-seam leg)

Round 4's claims were re-executed rather than assumed at the current head
(`c91f6cc22f`, i.e. round 4's `fec94db6bd` with `origin/develop` `1b989adf`
merged in; the dedicated PG database upgraded to the merged alembic head
`076`). Every file:line citation above was re-resolved at this head and still
holds (`authoritative_fold.py:433/477/481/597`, `executor.py:596/664/1341`,
`stores.py:222/406`, `orchestrator/master.py:379/440`,
`maistro_design/creative_graph.py:229`).

New test — `test_mixed_frontier_independence.py` (+1):

- `test_retryable_failure_beside_human_pause_keeps_the_pause_answerable` — the
  same repaired fold through the *human-decision* seam. `_commit_parked_frontier`
  is seam-agnostic: a human pause (`awaiting_human_answer`, run PAUSED) parks
  beside a retryable failure exactly as an external one does (run WAITING).
  The pre-fix probe had shown this shape stranding identically, but no lane
  test covered it. Pinned: run PAUSED on `ask` only, `pauses.ask.kind ==
  "hitl"`, `deferred_frontier == ("flaky",)`, the failed visit kept as
  evidence, `flaky.calls == 1` (the retry does not run while the answer is
  owed), the parking commit's resulting frontier; `submit_hitl_answer` queues
  the Run and the resumed walk runs the deferred retry exactly once to
  COMPLETED with the answer consumed and no leftover
  `pauses`/`deferred_frontier`.

Mutation evidence re-executed at this head with out-of-tree pytest plugins
(`/tmp/verify2721`, patching `authoritative_fold._fold_failures` at configure
time — the tree itself is untouched):

- pre-fix fold (both halves reverted): **6 failed, 3 passed** — the 5 round-4
  legs plus the new HITL leg; five raise `ValueError: cannot terminalize a
  Graph Run while logical frontier work is owed` (`executor.py:1341`), the
  exhausted leg observes `run=FAILED` before any settlement.
- park-branch absent (`_checkpoint_advancement` kept, roots kept): same 6 fail.
- partition-roots half absent: exactly
  `test_retry_fold_defers_a_fanin_whose_other_predecessor_is_parked` fails.
- `stores._require_external_receipt` no-op'd: exactly the 2 AC5 tests fail
  (92 pass). `stores._answerable_moment` duplicate-answer refusal removed
  (verbatim pre-guard copy): exactly the 2 one-logical-resolution regressions
  fail (92 pass).
- PG suite under the pre-fix fold: exactly
  `test_sibling_retry_keeps_the_parked_pause_durable_across_replicas` fails
  (8 pass), with `cannot terminalize` in its traceback.

Pre-fix vs head end states re-probed (`/tmp/verify2721/probe_prefix_endstates.py`,
real executor, InMemory store, both fan-in and no-fan-in shapes): pre-fix
`run_durable_graph` raises the terminalization `ValueError` and the persisted
record is `run=running`, `active_node_ids=()`, no `pauses`, `wait` NodeRun
`waiting` forever, and (with fan-in) the join already COMPLETED with the
parked branch's output absent. At head the retryable shape parks `WAITING`
with `pauses.wait` durable, `deferred_frontier=("flaky",)`, commit chain
`(flaky, wait) -> (wait,)`, and `submit_external_result` queues it; the
exhausted shape (budget spent in the parking frontier, both shapes) is the
unchanged residual above: `run=failed`, parked NodeRun `cancelled`, nothing
open, late delivery refused.

Validation at this head (live PostgreSQL `maistro_test_2721`, pgvector/pg18
container on 127.0.0.1:5434, alembic head 076):

- `pytest test_pg_external_settlement_replicas.py` (PG DSN set) — 9 passed,
  3 consecutive runs.
- `pytest test_mixed_frontier_independence.py` — 9 passed.
- `pytest test_pg_external_settlement_replicas.py test_hitl_settlement.py
  test_mixed_frontier_independence.py` (PG DSN set) — 103 passed, 0 skipped
  (9 PG replica legs + 85 HITL settlement + 9 mixed-frontier).
- `ruff check .` / `ruff format --check .` — clean.
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` — exit 0, 1201 reviewed identities → 1201
  findings, no ledger amendment.
- `scripts/check-suite-inventory.py` — delta bumped to +19 (7 net-new node
  IDs across rounds 4-5: 6 in `test_mixed_frontier_independence.py`, 1 in
  `test_pg_external_settlement_replicas.py`); 21 suites match.
- `scripts/check-test-duplicates.py`, `check-backlog-consistency.py`,
  `check-execution-lifecycles.py`, `check-ratchet-provenance.py`,
  `check-shipped-surface-truth.py`, `verify-monorepo-layout.sh` — all ok.
