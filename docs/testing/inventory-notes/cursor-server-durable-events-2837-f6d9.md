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

`packages/maistro-server/tests/api/test_main.py` (+2) pins the composition
root: the lifespan starts the tick with the server's Container and stops it at
shutdown, and a tick that cannot start fails startup.

No tests were removed and no skips were added.
