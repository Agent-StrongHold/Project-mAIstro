---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
---
# auto-2554-goal-widget-repair — real Goal/Run driven through the composition widget-data read (#2554)

One new test in `packages/hive-conductor/backend/tests`, in the existing
`test_project_composition_routes.py`; no existing test moved, was removed, or
was re-parametrized.

`test_widget_data_drives_a_real_goal_and_run_through_the_canonical_seams`
closes the repair finding recorded in `auto-2554-63b4.md` ("Open for
repair"): AC5 names "real Goal and backlog widgets", and until now only the
backlog leg was driven through the composition widget-data route with a real
resource. The new test creates a real Goal in the canonical Goal store the
Container wires (`create_goal` with a `GoalRevisionDraft`), admits a real
canonical Run bound to it through the admission binding
(`Run.goal_id`/`goal_revision`, walked to RUNNING), binds `goal-card` and
`run-card` instances on a Project composition, and reads their widget data
over HTTP. The Goal widget's answer is asserted to carry
`goal_state_source == "canonical_goal"` (the string only the scoped canonical
Goal reader produces), the bound revision's `desired_state`, and the admitted
Run as execution evidence; the Run widget's answer carries the run detail
with the immutable `goal_context` binding from admission. A bound-but-missing
goal id still answers `denied` — the no-oracle shape, unchanged.

Load-bearing proof: a scratch probe (run, then deleted) that performs the
same scenario *without* completing the engine bridge answers `denied` even
though the Goal exists in the canonical store — so the test's `ok` /
`canonical_goal` assertions can only pass through the real
`run_reader`/`goal_reader` seams the test completes (the same wiring
`create_container` builds for production; the `chat_run_spine` fixture ships
only the write-side seams). The negative probe result is recorded here, not
kept as a suite node.

No suite elsewhere gains or loses nodes.
