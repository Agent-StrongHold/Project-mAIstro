---
inventory-delta:
  packages/maistro-core/tests: +10
---

# 805-goal-reconciliation-enrollment

Ten new tests, all additions, plus four existing tests updated in place with
no node-ID change:

- `tests/goals/test_goal_enrollment.py` (+9): the production enrollment seam
  that gives #805 its one writer of reconciliation control rows —
  `enroll_goal` mirroring a committed canonical Goal's lineage into the
  control plane (Workspace/Project/owning Agent/revision), adopt-not-overwrite
  idempotence (a replayed enrollment preserves derived posture: pending wakes
  survive, a twin's live claim still fences), the lost create race adopting
  the winner's row, a real duplicate refusal surfacing loudly,
  `EnrollingGoalStore` delegating the full `GoalStore` protocol unchanged
  (revisions, reassignment, transition history, Subgoal lineage enrolled
  too), the authorized `ScopedGoalStore` route landing control rows (the
  shape the #1823 commit boundary resolves in production), the canonical
  commit staying durable when enrollment refuses, and a composed-Container
  parametrization over both the in-memory and SQLite backends proving a
  committed Goal is decidable on the very next sweep with no manual
  control-row write anywhere.

- `tests/goals/test_goal_reconciliation_production.py` (+1):
  `test_a_failed_run_replans_and_a_later_run_earns_success` — #805's required
  failed-Run scenario end-to-end in the shipped composition: the first
  pursuit Run gets claim lineage (NodeRun + leased Attempt) and is
  terminalized by the spine's own disposition write (FAILED cascades the open
  NodeRun); the canonical `run.terminal` change (recorded through the same
  store seam `GOAL_WAKE_PATTERNS`/`EventWakeBridge` writes) replans under a
  new decision key on the same Goal identity; the failed Run's row, error,
  NodeRun and Attempt evidence survive untouched; the replanned Run is
  executed by the real consumer tick and earns completion through the
  evidence chain; and no Run outcome moves Goal state — the control row is
  not settled and the canonical Goal stays `active` with two admissions
  recorded.

Updated in place (same node IDs, no count change):

- `tests/goals/test_goal_reconciliation_production.py` and
  `packages/hive-conductor/backend/tests/test_canonical_recovery_cadence.py`:
  the manual `goal_reconciliation_store.create_goal(...)` calls after
  `goal_store.create_goal(...)` are removed — enrollment is now production
  composition, so the old test-only control-row write would (correctly) hit
  the duplicate refusal. The cadence tests' crash-posture shaping (claims,
  admissions, wakes) is unchanged and still drives real durable rows.
- `tests/events/test_container_pg_durable_events.py`: the wired-store
  assertion now checks the deployment's durable `PgGoalStore` sits underneath
  the `EnrollingGoalStore` wrapper (`canonical_store` accessor) instead of
  expecting the wrapper to be the raw PG store.
