---
inventory-delta:
  packages/maistro-core/tests: +17
  packages/maistro-server/tests: +1
  packages/hive-conductor/backend/tests: +2
---
# 3091-post-turn-drain

Twenty collected tests in four new files, added when deferred post-turn work (the outcome write,
learning feedback and extraction an agent turn leaves behind after returning its response) was
bounded on admission and drained before shutdown releases the stores it writes through. Nothing
was removed or moved between suites.

- `packages/maistro-core/tests/agents/test_post_turn_scheduling.py` (thirteen): a burst of turns
  whose writes are all stuck never holds more than the limit of live tasks and loses none of them;
  a full scheduler makes the turn pay for its own work instead of dropping it, and a slot that frees
  admits a waiting turn; cancelling a turn while it waits for a slot, or while it pays for its own
  work, still lets its write land; post-turn work that schedules more post-turn work does not
  deadlock, and work that fails does not fail the turn; tasks left on a closed loop take no
  admission; and the drain waits for in-flight work, is bounded and logs instead of raising, is
  harmless twice, waits for work scheduled while it waits, and does not wait for itself.
- `packages/maistro-core/tests/test_container_post_turn_drain.py` (four): the Container lets a
  deferred outcome write land before its storage closes, still releases storage when the drain
  reaches its bound or fails, and writes and releases once when closed twice.
- `packages/maistro-server/tests/test_post_turn_drain_teardown.py` (one): server shutdown drains
  post-turn work before it flushes the usage log and closes the Container.
- `packages/hive-conductor/backend/tests/test_engine_stop_post_turn_drain.py` (two): stopping the
  Hive engine waits for a deferred write, and is bounded when a write never finishes.
