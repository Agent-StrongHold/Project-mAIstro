---
inventory-delta:
  packages/maistro-core/tests: +3
---

# 805-goal-reconciliation-enrollment

Three new tests, all additions, plus one production fence. Everything else this
lane once touched has been reconciled back onto the develop tip (#2629 epic),
which already ships the production enrollment this issue needs.

- `tests/goals/test_goal_reconciliation_production.py`
  (+3, `test_a_terminal_canonical_goal_refuses_physical_admission`,
  `test_every_terminal_status_refuses_physical_admission` and
  `test_a_failed_run_replans_and_a_later_run_earns_success`):

  - The terminal-refusal test pins the last fence in
    `GoalRunAdmitter.admit` (`production.py`): a control row that trails a
    canonical terminal transition (crash between the two durable writes)
    must not admit a pursuit Run for a Goal that can no longer be pursued —
    `GoalPursuitUnresolvable` is raised and no Run row is created. This is
    the one production-code delta the lane adds on top of develop.

    Round-12 precision repair: as first written the test filed its Goal under
    the module-level `PROJECT` literal, which the `spine` fixture's canonical
    Project scope does not contain. The Run store's own
    `_validate_graph_scope` then raised `RunIntegrityError`, so the test
    passed with the fence removed — it asserted the fence while depending on
    an unrelated refusal. It now files the Goal under the spine's real
    project and admits a live pursuit Run first, so the Goal's status is the
    only variable. Negative proof re-run with the fence replaced by
    `if False:`: both terminal tests fail with `DID NOT RAISE
    GoalPursuitUnresolvable`, and pass again with the fence restored.

  - The per-status test closes the gap the single-status test left: the fence
    is asserted over the whole `TERMINAL_GOAL_STATUSES` vocabulary
    (`cancelled`, `failed`, `satisfied`, `superseded`) rather than only
    `cancelled`. `satisfied` matters most — the Goal authority completed it
    on evidence, and a control row that trails that transition must not
    start a fresh pursuit either.

  - The failed-Run scenario is #805's required
    failed-Run → replan → later-success demonstration end to end in the
    shipped composition: the first pursuit Run gets claim lineage
    (NodeRun + leased Attempt) and is terminalized by the spine's own
    disposition write (FAILED cascades the open NodeRun); the canonical
    `run.terminal` change (recorded through the same store seam
    `GOAL_WAKE_PATTERNS`/`EventWakeBridge` writes) replans under a new
    decision key on the same Goal identity; the failed Run's row, error,
    NodeRun and Attempt evidence survive untouched; the replanned Run is
    executed by the real consumer tick (`execute_admitted_runs_accounting`)
    and earns completion through the evidence chain; and no Run outcome
    moves Goal state — the control row is not settled and the canonical
    Goal stays `active` with two admissions recorded. Enrollment of the
    committed Goal happens through the #804 activation seam
    (`CanonicalGoalChangeBridge`) wired by `create_container` — no manual
    control-row write anywhere.

Removed with cause (not a deletion of coverage — the coverage moved to
develop before this branch):

- `tests/goals/test_goal_enrollment.py` (+9 in the earlier round) and
  `src/maistro/goals/reconciliation/enrollment.py`
  (`EnrollingGoalStore`/`enroll_goal`): develop tip landed the same
  production enrollment as the #804 activation seam
  (`CanonicalGoalChangeBridge` in `goals/reconciliation/discovery.py`),
  which wraps the canonical store below `ScopedGoalStore`, enrolls every
  committed Goal change (chat-created or canonical-service-created — the
  #805 "Goals created outside chat" requirement), records the deduplicated
  durable wake keyed by the deterministic canonical event id, and persists
  the `goal.changed` canonical Event. Keeping the wrapper would have meant
  two competing production writers of reconciliation control rows, and
  unwired it would have been dead code. Develop's
  `test_goal_discovery_bridge.py` + `test_goal_container_wiring.py` +
  `test_canonical_recovery_cadence.py` carry the enrollment coverage
  (create-enrolls-wakes-and-publishes, adoption, terminal projections,
  activated-seam composition).

`packages/hive-conductor/backend/tests` is unchanged against develop (net);
`packages/maistro-core/tests` is +2.
