---
inventory-delta:
  packages/hive-conductor/backend/tests: +3
  packages/maistro-core/tests: +33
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

## maistro-core/tests +31

- `tests/goals/test_goal_discovery_bridge.py` (32 node IDs, parametrized
  over the in-memory and SQLite control twins): enrollment facts, wake
  identity/dedupe across replayed events, adoption on enrollment races,
  the terminal projection (satisfied settles, cancelled withdraws, no
  wake after terminal), failure containment (enroll/publish failure is
  loud but the commit stands), and read-only delegation through the
  bridge.
- `tests/goals/test_goal_container_wiring.py` (+1):
  `test_create_container_activates_the_goal_change_seam` pins the
  composition — the Container's goal store is the bridge, and a commit
  through it enrolls + wakes + publishes with no test-written facts.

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

Verification at this branch: `packages/maistro-core/tests` 18251 passed /
1385 skipped (with `MAISTRO_TEST_DATABASE_URL` set against the compose
PostgreSQL, 219 goals-suite node IDs collected including the PG legs);
`packages/hive-conductor/backend/tests` 4772 passed / 121 skipped;
`packages/maistro-core/tests/events/test_container_pg_durable_events.py`
16 passed against real PostgreSQL.
