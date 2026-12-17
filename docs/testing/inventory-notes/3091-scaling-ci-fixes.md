---
inventory-delta:
  packages/maistro-core/tests: +37
  packages/maistro-server/tests: +6
---
# 3091-scaling-ci-fixes

Forty-three tests added while getting pull request 3091's checks to pass. Only
tests were added; none was removed or moved between suites, so no compensating
change is hidden in these numbers. One existing test was renamed in place
(`test_apply_memory_exact_budget_and_floor_div` became
`test_memory_block_exact_budget_and_floor_div`), which does not change a count.

`packages/maistro-core/tests` gains thirty-seven:

- `tests/persistence/test_session_ttl_purge.py`, one: append-driven retention
  across the purge interval.
- `tests/memory/working_graph/test_session_manager.py`, seventeen: checkpoints
  and clean closes, re-recording a memory id, the default similarity and the
  byte estimates, rehydration sources and their byte caps, refusals when
  nothing can be evicted, callers waiting on a session that is mid-flush, the
  idle reaper retrying after a failed sweep, `close_all` with a graph backend
  that fails to close, a durable store without `store_batch`, and two
  `Container.aclose` cases.
- `tests/agents/test_context_builder.py`, nine: where dynamic context lands
  relative to history, and which message carries the history cache breakpoint.
- `tests/memory/test_engine.py`, nine, and `tests/persistence/test_init.py`,
  one: fallbacks for unusable pool settings in the environment.

`packages/maistro-server/tests` gains six, in `tests/api/test_main.py`: the
lifespan releasing the shared rate-limit backend.
