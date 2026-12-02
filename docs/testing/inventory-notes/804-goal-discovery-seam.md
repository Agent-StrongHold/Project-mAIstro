---
inventory-delta:
  packages/hive-conductor/backend/tests: +3
  packages/maistro-core/tests: +39
---

# 804-goal-discovery-seam

Epic #804 (M3-D) owns the integrated capability: the persistent Workspace
Agent discovers canonical Goals and each active Goal holds restart-safe
reconciliation state. Before this change the #806 control plane was wired but
dormant in production — nothing ever created a control-plane row for a
committed canonical Goal, so no profile discovered anything and every
container-level test had to write the control row by hand. This round lands
the production discovery seam (`maistro.goals.reconciliation.discovery`):

- `CanonicalGoalChangeBridge` wraps the canonical `GoalStore` in
  `create_container`. Each committed create/revise/transition/reassign
  enrolls the derived control row (adopt-on-conflict), records the durable
  wake keyed by the change's deterministic canonical `goal.changed` event
  id, and publishes that event through the canonical event plane — the
  "first canonical Goal event producer" the issue-#7 handoff named as the
  prerequisite for the wake bridge, with `EventWakeBridge` remaining the
  declarative mapping for future event-plane consumers.
- `wire_goal_reconciliation`'s PostgreSQL in-memory fallback stays the
  documented limitation (the control-plane PG twin remains the tracked
  follow-up per #806's closure); under PG the canonical Goal and the
  `goal.changed` event are durable while control state is process-local.
- `GoalReconciliationStore.settle_goal` (both twins): the unfenced,
  idempotent projection of the Goal authority's satisfied decision, called
  by the bridge's transition projection — terminal postures stay terminal.

## maistro-core/tests +39

- `tests/goals/test_goal_discovery_bridge.py` (38 node IDs, parametrized
  over the in-memory and SQLite control twins): enrollment facts, wake
  identity/dedupe across replayed events, adoption on enrollment races,
  the terminal projection (satisfied settles, cancelled withdraws, no
  wake after terminal, an already-terminal control row is never
  re-projected), failure containment (enroll/publish failure is loud but
  the commit stands), and read-only delegation through the bridge.
- `tests/goals/test_goal_container_wiring.py` (+1):
  `test_create_container_activates_the_goal_change_seam` pins the
  composition — the Container's goal store is the bridge, and a commit
  through it enrolls + wakes + publishes with no test-written facts.

### CI-repair additions (exact-debt-ledger + diff coverage)

Three documented contracts of the seam had no test, and the diff-coverage
gate scores them per file (lines 90% / branch arcs 80%): `discovery.py`
measured 94.1% of lines and 70% of its 10 changed branch arcs against the
full maistro-core suite with live PostgreSQL legs. The missing arcs were
the twin-writer adoption in `_enroll` (`except GoalReconciliationError` →
adopt the row that landed, re-raise when nothing did) and the
already-terminal control row in `transition_goal`. +6 node IDs:

- `TestEnrollmentSurvivesATwinWriterRace` (2 tests × 2 twins) over a
  delegating `_ConflictingControlStore` whose `create_goal` raises the
  store's own conflict: the adopted enrollment still wakes and publishes,
  and a conflict with no row to adopt stays loud — matched on the conflict
  message, because a swallowed adoption surfaces later as an "unknown
  Goal" wake failure and would otherwise read as loud.
- `test_a_terminal_control_row_is_never_re_projected` (× 2 twins): a
  withdrawn control row keeps its posture when the Goal authority later
  records `satisfied`, the canonical commit still stands, and no second
  `goal.changed` transition Event is minted.

Mutation-probed at this branch (each probe patched the bridge, never the
test): dropping the adopt branch fails the race test with the propagated
`GoalReconciliationError`; swallowing a row-less conflict fails the
loudness test on the message match; removing the terminal-row guard fails
the re-projection test on the minted Event. With the three in place
`discovery.py` measures line-rate 1.0 / branch-rate 1.0.

Compensating changes (no net movement) in
`tests/goals/test_goal_reconciliation_production.py` and
`tests/events/test_container_pg_durable_events.py`: the container-level
#805/#806 suites stopped hand-creating control rows (the seam owns that
now), the crash-replay decision key moved from `:discovery` to the
committed change's canonical event id, the never-notified cadence test was
rewritten as the honest residual window (canonical commit + enrollment
with the wake write lost — discovered under the stable discovery key), and
the PG wiring leg proves the bridge's authority is the pool's durable
store. That leg asserts the Container serves the bridge and then reads the
committed Goal — and its first revision — back through a `PgGoalStore`
built directly on the pool, so a split backend (in-memory authority behind
a PostgreSQL-looking seam) fails the leg instead of passing a type check.
The bridge deliberately exposes no accessor to the store it wraps: an
unwrap seam is a way to commit around the activation contract, and a
read-only property with no in-package reader is exactly the dead surface
`exact-debt-ledger` ratchets. Mutation-probed at this branch: forcing
`wire_goal_store` to return the in-memory twin while still creating the
PG schema turns the leg red on `assert None == Goal(...)`.

## hive-conductor/backend/tests +3

`tests/test_canonical_recovery_cadence.py`:

- `test_cadence_discovers_a_goal_whose_wake_write_was_lost` — the residual
  crash boundary repaired by the bounded tick.
- `test_cadence_discovers_a_goal_committed_through_the_production_seam`
  — the epic's production path end to end: a Goal committed with no chat
  session and no test-written control facts is discovered by the operator
  cadence and reconciled into one canonical QUEUED pursuit Run bound to the
  Goal and its revision, with the durable `goal.changed` event inspectable.
- `test_cadence_replans_through_a_committed_revision` — a revision committed
  through the seam wakes the parked Goal and the next tick admits new work
  bound to revision 2.

`test_cadence_never_pursues_a_cancelled_goal` pins the terminal projection:
a cancelled canonical Goal never admits pursuit work.

Verification at this branch, all legs against a real pgvector/pg18 server
(`MAISTRO_TEST_DATABASE_URL` + `MAISTRO_REQUIRE_PG_LEGS=1`, chain at head):

- `tests/goals` 221 passed / 24 skipped; `tests/events` + `tests/goals`
  together 832 passed / 4 skipped, no `Event loop is closed` output.
- `tests/events/test_container_pg_durable_events.py` 16 passed.
- The `coverage (PostgreSQL)` producer's maistro-core suite list: 7191
  passed / 96 skipped / 4 xfailed in ~7 min. The 28 `Event loop is closed`
  lines that job annotates in CI are `aiosqlite` connection-thread teardown
  warnings from `tests/runs/test_sqlite_store.py`, not failures.
- Full `packages/maistro-core/tests`, measured one commit before the three
  additions above: 19489 passed / 164 skipped / 7 xfailed and 6 failures,
  all six in `tests/capabilities/test_pg_invocation_contention.py`
  (`assert 2 == 1` on invocation-claim contention) — a suite this surface
  does not touch; not investigated here.
- `packages/hive-conductor/backend/tests` 4772 passed / 121 skipped.
