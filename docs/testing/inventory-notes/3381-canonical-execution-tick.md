---
inventory-delta:
  packages/maistro-server/tests: +18
---

# maistro-server ticks canonical execution (#3381)

`packages/maistro-server/tests/test_canonical_execution_tick.py` (new, 16 tests)
pins the cadence: one tick starts a queued schedule Run and resumes an elapsed
pause, two concurrent ticks resume that pause once, a failing half does not
silence the others, a queued multi-node Graph completes, a Hive legacy Graph
stays queued, recovery still runs when the event publisher is absent, a missing
Container is a no-op, a synchronous tick result counts as nothing, and a started
cadence keeps ticking until it is stopped.

The remaining tests cover the stop paths the diff-coverage gate requires:
stopping with no cadence, a cadence that already finished, cancelling the stop
call, cancelling the cadence during stop, joining when the registered stop event
is already cleared, leaving a replacement cadence registered, and cancelling a
tick that outlives the stop deadline. The module is fully covered.

`packages/maistro-server/tests/api/test_main.py` (+2) pins the composition root:
the lifespan starts the tick with the server's Container and stops it at
shutdown, and a tick that cannot start fails startup.

No tests were removed and no skips were added.
