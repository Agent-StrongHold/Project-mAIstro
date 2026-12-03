---
inventory-delta:
  tests/: +0
---

# M1-E2 convergence re-validation at exact head `5d3ce4e6f1ee` (#62)

Independent first-hand re-validation of the #62 acceptance criteria at the
lane head (`5d3ce4e6f1eee425693ba0b1f2bb9a24365d3709`, tree clean, base ==
head). No source, test, workflow or ledger file changed in this round; the
note records the AC-to-tests map the #62 DoD asks for, with every claim
re-executed against a real migrated PostgreSQL 18 (pgvector/pgvector:pg18,
`alembic upgrade head` -> `075`) rather than trusted from earlier rounds.

Prior art credited, not re-claimed: #1034, #1373, #1553, #2153, #2472
(#2468's repair), the #232 R1 PG characterization (certified against
`22a01826727e`, an ancestor of this head), and the #1611/#1618 evidence pack.
Children #462, #837, #1151, #1192 are closed; their suites run at this head.

## Validation executed at this head

- `uv run ruff check .` — pass. `uv run ruff format --check .` — pass.
- `uv run alembic upgrade head` against the scratch PG — 075 applied.
- `uv run pytest packages/maistro-core/tests/runs/
  packages/maistro-core/tests/events/ -q` with
  `MAISTRO_TEST_PG_DSN`/`MAISTRO_TEST_DATABASE_URL` set — **2707 passed,
  8 skipped** (the 8 are memory-store purge variants whose PG legs pass in
  the same run; e.g. `test_envelope.py::...purge`).
- `uv run pytest packages/maistro-core/tests/graph/durable_runs/ -q` —
  **934 passed, 4 xfailed** (strict, reason-recorded).
- `uv run pytest packages/maistro-core/tests/runs/test_pg_spine_crash_windows.py -q`
  on real PG — **16 passed**.
- `test_pg_recovery_disposition_events.py` +
  `test_pg_two_worker_cancellation_1242.py` +
  `test_pg_recovered_attempt_disposition.py` +
  `test_pg_result_repair_lock_order.py` on real PG — **21 passed**.
- `test_pause_reason_wakers.py` + `packages/maistro-core/tests/failpoints/` —
  **57 passed**.
- `packages/hive-conductor/backend/tests/test_dag_recovery.py`,
  `test_self_repair_recovery.py`, `test_canonical_dag_runner.py` — **58 passed**.
- `packages/maistro-server/tests -k "recover or recovery or abandoned"` —
  **20 passed**.
- Node-targeted negatives:
  `test_container_terminal_replay_refusal.py`,
  `test_recovery_evidence_pack.py::test_stale_worker_cannot_rewrite_after_fence_rotation`,
  `::test_replayed_recovery_fact_keeps_one_event_id` — **4 passed**.

## AC-to-tests map (#62)

- **AC1 (worker death/lease expiry and crash between Attempt-terminal/logical
  Run writes recover the same Run/NodeRun/Attempt with the winning fence)**
  -> `test_pg_spine_crash_windows.py` (16 cases on real PG: terminal spine
  repairs stale RUNNING continuation; settlement lost after the last NodeRun
  commits; elapsed claim resumed by the due tick; live claim left to its
  walker); lease expiry reclaim + interrupted-reclaim replay through
  `test_pg_two_worker_cancellation_1242.py`,
  `test_pg_recovered_attempt_disposition.py`; fence proof
  `test_stale_worker_cannot_rewrite_after_fence_rotation`,
  `StaleExecutionFence` (`pg_store.py:1806`). Crash model: exact commit-seam
  `BaseException` on independent pools, i.e. restart/replica modeling, not an
  OS `kill -9` harness — the suite header and the #232 certified scope say so
  explicitly.
- **AC2 (one canonical persisted EventEnvelope per applied disposition,
  exactly correlated, reproducible after fresh-process restart)**
  -> `test_pg_recovery_disposition_events.py::test_the_sweep_persists_one_canonical_disposition_that_a_replica_rediscovers`
  (real PG: one row, sequence 1, workspace/run/node_run/attempt/correlation
  asserted; a fresh-container replica reopens the same `event_id` and re-emits
  idempotently with no second sequence). Production wiring:
  `CanonicalRecoveryEventSink` sets workspace/project/run/node_run/attempt
  from the canonical Run (`runs/recovery_events.py`); the Container sweep and
  terminal replay construct the reconciler with `self._recovery_events()`
  (`container.py:1566`, `:1770`), not the bare bus — #2468's missing
  injection is closed at this head.
- **AC3 (canonical event storage failure visible, no claimed delivery,
  reconciliable; legacy trigger consumer downstream only)**
  -> `test_a_canonical_append_failure_claims_nothing_and_stays_reconcilable`
  (`test_recovery_event_seam.py:361`): store fault raises (visible), no
  envelope and no legacy delivery exist, and the healed store re-emits the
  same logical fact once under the identity it always had.
  `CanonicalEventPublisher.emit` is persist-first and projects onto the legacy
  bus only when `append_with_disposition` reports `inserted`
  (`events/publisher.py:74`). Known residual (accepted at the #2468
  closeout): the append is not atomic with the disposition commit, and
  `_reconcile_unreconciled_terminal_attempts` scans `RUNNING` only
  (`container.py:1778`), so a WAITING Run whose announcement failed has no
  demonstrated *autonomous* redrive — reconciliable by the proven heal path,
  not self-healing.
- **AC4 (timer/HITL/remote-delegation waits have real wakers or explicit
  fail-closed) -> `test_pause_reason_wakers.py`**: mechanically proves every
  `PAUSE_RESUME_CONDITIONS` reason names a reachable production waker
  (entrypoint exists, has a non-test caller, calls the canonical API, accepted
  parked status matches, and a drain can select the Run). `UNWOKEN` ledger is
  empty at this head — no reason is left indeterminate. Production callers:
  hive HITL routes tick `expire_hitl_pauses`
  (`hive-conductor/backend/routes/hitl.py:692`);
  `registered_dag_recovery`/`canonical_dag_runner`/`evolution_graph` tick
  `resume_due_graph_runs`/`recover_queued_graph_runs`/`poll_external_results`.
- **AC5 (no stale worker/replica/legacy projection overwrites the winning
  disposition; missed physical effects have an explicit uncertain/retry
  guard)** -> `test_two_replicas_sweeping_concurrently_converge_on_one_settlement`
  (real PG), `test_pg_result_repair_lock_order.py`,
  `test_container_terminal_replay_refusal.py`,
  `test_replayed_recovery_fact_keeps_one_event_id`; uncertain guards:
  `CancellationCause.UNCERTAIN` (`runs/cancellation.py:69`),
  `DeliveryDisposition.INDETERMINATE` + `uncertain_prior_dispatch`
  (`events/invocations.py`), and
  `test_committed_success_with_lost_acknowledgement_replays_without_execution`
  (replay without a second physical try).
- **AC6 (exact-head strict real-PG crash+resume, negative
  duplicate-dispatch/duplicate-event tests, production-lifespan evidence)**
  -> this note is the exact-SHA record (head `5d3ce4e6f1ee`, clean tree);
  real-PG crash+resume is the 16-case suite above; negative duplicates:
  `test_a_retry_sweep_and_a_replica_reannounce_cannot_duplicate_the_fact`
  (`test_recovery_event_seam.py:326`), the two-replica PG convergence case,
  `LiveAttemptOwned` claim-theft refusal
  (`attempt_executor.py:254`), and store-level idempotency on `event_id`
  (`pg_envelope.py` advisory-lock + existing-row short-circuit;
  `envelope.py:354`). Production-lifespan evidence:
  `docs/testing/recovery-evidence-pack.md` +
  `recovery-evidence-ledger.json` (five scenarios, all contract-green, rerun
  green at this head). Note: the pack's closing sentence "Postgres parity for
  the same contracts is still owned by #62 / #1151 production wiring" predates
  `test_pg_spine_crash_windows.py` and is stale-but-conservative at this head.

## Verdict basis

Every #62 acceptance criterion has first-hand, re-executed evidence at this
head. No repair was needed; no test counts moved. Residual risks recorded
above (commit-seam crash model instead of an OS-kill harness; the accepted
#2468 append-failure redrive window) are documented upstream and do not
contradict any AC wording at this head.
