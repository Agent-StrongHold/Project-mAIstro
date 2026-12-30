---
inventory-delta:
  packages/maistro-server/tests: +13
---

# maistro-server ticks durable events (#3334)

`packages/maistro-server/tests/test_durable_event_tick.py` (new, 5 tests) pins
the cadence: one tick calls `Container.process_durable_events` with the
configured limit, a failing tick is logged and retried on the next cadence, a
Container without the tick is a no-op, cancellation propagates, and a started
cadence keeps ticking until it is stopped, with a second start keeping one
cadence.

Six further tests cover the stop and edge paths the diff-coverage gate
requires: stopping with no cadence, a synchronous tick result, a cadence
that already finished, cancelling the stop call, cancelling the cadence
during stop, and cancelling a tick that outlives the stop deadline. The
module is fully covered.

`packages/maistro-server/tests/api/test_main.py` (+2) pins the composition
root: the lifespan starts the tick with the server's Container and stops it at
shutdown, and a tick that cannot start fails startup.

No tests were removed and no skips were added.
