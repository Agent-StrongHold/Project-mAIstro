---
inventory-delta:
  packages/maistro-core/tests: +1
---
# 2724 progressing-park through the timer seam

Adds
`test_ready_successors_progress_beside_a_timer_wait_and_wakeup_preserved`
to `packages/maistro-core/tests/graph/durable_runs/test_mixed_frontier_independence.py`
(+1 node in `packages/maistro-core/tests`).

The progressing-park repair (#2724 AC1) was executed on real PostgreSQL beside
a *human* pause; this node pins the same behavior through the *timer* seam on
the in-memory store, where the parked member is a timer-resumable poll with a
future wakeup instead of an answer-gated human pause. It proves four legs the
human-pause probe cannot reach:

- a ready two-hop chain completes while a timer-resumable wait parks (no
  `deferred_frontier`), and the re-park restores the parked member to the
  frontier with the pause's own future `resume_at` preserved as the run's
  wakeup (the wakeup is derived from the persisted pause entry, never
  re-derived);
- an early resume — the tick clock strictly before the wakeup — dispatches
  nothing: the parked member is skipped by `_executable_frontier`, the node
  body is not re-entered (`calls` stays 1), and neither the wakeup nor the
  pause entry is consumed or shifted;
- the resume at the wakeup re-polls exactly once (`calls` becomes 2 through
  the persisted pause carry stamping `resumed_pause`) and the Run completes;
- no pause metadata or deferred-frontier residue survives completion.

It also pins the identity re-park rule the repair needed: a fold that reloaded
a record whose reactivation was never persisted (its frontier dispatched
nothing, so no NodeRun checkpoint intervened) re-parks onto the persisted
status without an identity lifecycle transition, and the progressing-park
persistently records RUNNING through `_running_run` so the walk keeps going.
`_requires_continuation_redispatch` takes the walk's tick clock for the same
reason: an elapsed-poll pause is re-dispatched by the clock that judged the
run resume-due, which is what keeps a fixed/simulated tick authoritative.

This is in-memory canonical-seam evidence; the real-PG legs for the human
pause live in `test_pg_external_human_branch_requirements_2724.py` and are
covered by the `2724-a10-pg-human-branch-progress` note.
