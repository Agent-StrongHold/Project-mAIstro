---
inventory-delta:
  packages/maistro-canvas/tests: +4
---

# The reaper's exhausted receipt follows the committed canonical winner (#2820)

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->

Four cases close #2820's reaper/cancel race in the Canvas suite; no other
suite moved.

**+1** in `packages/maistro-canvas/tests/test_job_runner_lifecycle.py` names the
primary interleaving: an exhausted RUNNING receipt whose canonical cancel had
already committed (via the real `CanvasCanonicalExecution.cancel` on the
reference RunStore) while the cancel's own receipt write had not landed — a
crash inside `cancel_job`'s window. Before the fix, `reap_once` called
`fail_job_execution` (whose `fail()` no-ops on the terminal Run) and then
terminalized the receipt FAILED over the committed CANCELLED winner. The
receipt now projects onto the winner through the same table `cancel_job` uses,
the reaper's fenced FAILED write is refused behind that projection, and the
returned reaped record re-reads to report the winning state instead of the
stale one.

**+1** in `packages/maistro-canvas/tests/test_canonical_execution.py` pins the
mid-reconciliation interleaving at the adapter contract level: a cancel whose
canonical leg commits while ``fail()`` is still settling the abandoned Attempt
is the winner — ``fail`` answers with the committed CANCELLED status instead of
overwriting it (the injected leg is the store's real transition/reclaim
writer; only the ordering is doubled), and the store's run cascade settles the
open NodeRun without any fabricated failure.

**+1** in the same lifecycle module covers the degenerate path behind the
honest-return re-read: a superseded receipt whose row vanishes before the
re-read (deleted/purged under another scope) leaves the sweep intact, reporting
its own disposition rather than crashing — the only uncovered arc the re-read
introduced.

**+1** in `packages/maistro-canvas/tests/test_canonical_executor_integration.py`
pins the opposite interleaving: the reaper's canonical failure commits while a
user cancel is already in flight (after `cancel_job`'s up-front projection read
a still-live Run, before its receipt write — only the interleaving is doubled,
via the adapter's real `fail`/`cancel` writers). Before the fix the cancel's
unconditional receipt write relabelled CANCELLED over the committed FAILED Run;
`cancel()` now reports the winner and `cancel_job` adopts it. This complements
the two pre-existing adoption cases (late COMPLETED / late FAILED), which cover
the same ordering when the winner had already terminalized before the cancel
arrived.
