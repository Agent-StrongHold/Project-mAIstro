# ATTEMPT-RETRO — #2876 (L2876): allocation fixed — loop-bound engine cache

## What I tried
- Built on the prior round's reproduction (74 `Connection._cancel` warnings,
  origin ending in asyncpg `_cancel_current_command` on a dead loop).
- Re-ran the 3-test probe at the assigned head to confirm the warning still
  reproduced, then wrote five progressively-instrumented probes
  (`/tmp/probe2876_instr.py` → `/tmp/probe2876_v7.py`) with loop-tagged,
  file-logged SQLAlchemy pool events and explicit session
  `__aenter__`/`__aexit__` tracing, plus coroutine-origin tracking.
- Pinned the true mechanism: the `lru_cache(1)` engine hands loop-A-bound
  asyncpg connections to loop B (`RuntimeError: Future attached to a
  different loop`); terminating such a connection spawns `Connection._cancel`
  on the dead loop via `loop.create_task`.
- Implemented the allocation fix: loop-aware engine cache in
  `packages/maistro-core/src/maistro/memory/store.py` (`get_engine` retires
  closed-loop engines, force-terminating idle pool connections synchronously
  via asyncpg `terminate()`; factory derived from the engine) and a
  cancellation-atomic session unwind in `_write_record`
  (`packages/maistro-core/src/maistro/tasks/queue.py`,
  `_close_session_across_recancels`).
- Added 8 structural tests + inventory note; ran ruff, mypy, the full
  memory+tasks suites, the named hive file, the battery neighborhood, and
  the CI quality gates with their exact args.

## What worked
- The battery neighborhood after the fix: **916 passed, 4 skipped in 37.5s;
  0 `Connection._cancel` RuntimeWarnings; 0 non-checked-in SAWarnings**
  (before: 913 passed in 226s, 74 + 25 of each). `/tmp/2876-battery-after3.log`.
- `pytest packages/maistro-core/tests/memory packages/maistro-core/tests/tasks -q`
  with live PG: **1997 passed, 10 skipped**. Named hive file: 19 passed.
- All gates exit 0: ruff check/format, radon ratchet (124→124), vulture
  ledger (1195→1195), reachability, promotion surface, suite inventory
  (+8 note), test-duplicates, doc-links, backlog consistency. The thread
  warning in `test_working_log_store_conformance.py` was verified
  pre-existing by running that file in a throwaway worktree at the base head.
- The live-PG retirement test caught a real bug in my own first walk
  (`driver_connection` is the raw asyncpg connection, not an adapter with
  `_connection`) — the test failed until the walk was fixed, which also
  dropped the battery's unclosed-connection warnings from 90 to 8.

## What didn't
- The prior retros' "(b) `_settle_cancelled` single-cancel discipline" does
  not map to a real re-cancel: `asyncio.wait_for(asyncio.shield(t), ...)`
  cancels the shield container, not the inner task. I did not churn that
  method without evidence; the real second-cancel source is
  `drain_persistence` re-cancelling unsettled writes, which the shielded
  unwind now covers.
- The residual `unclosed connection`/`unclosed transport` ResourceWarnings
  (~8 connections per battery run) could not be fixed within scope: a cancel
  landing inside SQLAlchemy's connect-event dispatch leaks the Connection
  (`_ConnectionRecord.__connect` runs the dispatch outside its `try`) —
  unreachable from `_write_record` or the pool walk. Confirmed with a
  standalone gate experiment; documented in ISSUE-2876-NOTES.md as a
  separate upstream-boundary issue.
- `check-diff-coverage` was not run (needs a coverage.xml run over the whole
  diff surface; the two new test files exercise the changed functions
  directly).

## What might work next
- File the upstream-boundary issue for the connect-dispatch cancellation
  leak (repro in ISSUE-2876-NOTES.md); an upstream SQLAlchemy fix belongs in
  `_ConnectionRecord.__connect` (terminate `dbapi_connection` on failure).
- Consider `reset_engine_cache()` in the hive suite's autouse env scrub if
  any other loop-bound engine user appears; the cache fix makes it optional.
- `check-diff-coverage` with a coverage run over the diff before merge.

## Checkpoint
- checked: 1 issue; done: 1 (allocation fix + tests + notes); skipped: 0;
  errors: 0. Worktree left clean after the final commit.
