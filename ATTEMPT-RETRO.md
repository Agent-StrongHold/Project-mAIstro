# ATTEMPT-RETRO — #2876 round 2 (L2876): warning reproduced, coroutine-origin trace captured

## What I tried
- Built on prior commit 08365d0b20 (blocked: unreproduced). Read dispatch evidence: issue body names the #41 battery (`packages/maistro-core/tests/tasks/test_pg_admission*.py`) and full hive suite in one process as the reproduction conditions; captured sources contain no verbatim original battery command.
- Source-level asyncpg analysis: `Connection._cancel` is spawned only by `_cancel_current_command` (connection.py:1711-1713) via `protocol._request_cancel` (protocol.pyx:616-633, fired when a query waiter is cancelled or command times out); warning fires only if the loop stops before that task's first step.
- Found the poison: `TaskQueue._persist` writes receipts fire-and-forget through `maistro.memory.store.get_async_session_factory` — an `lru_cache(1)` engine built from the first-configured `DATABASE_URL`; the hive suite's autouse env scrub cannot evict it, so a DB-configured earlier test leaves every later test (incl. the named one) writing to a real asyncpg engine.
- Ran the locate pass the prior retros prescribed: whole battery dir `packages/maistro-core/tests/tasks` (898 tests) + the named hive file, ONE pytest process, suite order, scratch PG configured (`DATABASE_URL`/`MAISTRO_TEST_PG_DSN`), `PYTHONASYNCIODEBUG=1` + origin tracking 25, custom locator plugin (no tracemalloc). `/tmp/2876-battery-locate.log`.
- Turned the first warning into an error (`-W error::RuntimeWarning`) to name the first order-dependent test; wrote a 3-test minimal probe (`/tmp/probe2876_chain.py`: poison → instant-return named shape → `gc.collect()`).

## What worked
- The battery run: **913 passed, 4 skipped in 226.19s, 74 captured `RuntimeWarning: coroutine 'Connection._cancel' was never awaited`** across 14 battery files, each with the full origin traceback ending in `sqlalchemy ... _terminate_graceful_close` → asyncpg `Connection.close` → `_cancel_current_command` (connection.py:1713) — the trace the issue asked for. Companion `SAWarning: garbage collector is cleaning up non-checked-in connection` names the abandonment.
- The minimal probe reproduced the whole chain in 2.7s: poisoned cache → write task destroyed pending at `Runner.close` (`_cancel_all_tasks` destroys a task mid-query, its session unwind never runs) → pooled connection abandoned → later GC finalizes it via `_terminate_graceful_close` → in-flight command cancel spawns `_cancel` → loop stops before its first step.
- `uv run ruff check .` and `ruff format --check .`: both exit 0. Documentation-only change; no inventory delta.

## What didn't
- The allocation-level fix was NOT implemented: three candidate repairs exist (shield the write's session unwind in `_write_record`; stop `_settle_cancelled` re-cancelling mid-unwind tasks; engine-cache reset in fixtures), each touching ADR-018/#849 receipt semantics, and the destruction path is not fixed by shielding alone. Validating them against the 898-test battery exceeded the round budget.
- No regression test added: the warning is GC-timing dependent; a faithful pin needs a structural assertion plus an inventory note — deliberately deferred.
- The prior full-hive traced slice (7%) could never reproduce: with no PG configured the memory-store factory is `None`, no asyncpg connection exists, and the run ended alphabetically before the named file.

## What might work next
- Implement (a) shielded session unwind in `TaskQueue._write_record` + (b) `_settle_cancelled` single-cancel discipline; re-run the one-process battery command in ISSUE-2876-NOTES.md and require the `_cancel` warning count to drop to 0, SAWarnings included.
- Decide whether suite fixtures should `reset_engine_cache()` per test (fix c) — that is test-isolation policy, arguably part of the poison rather than the allocation; keep it explicit.
- Add a structural regression test (cancelled write checks its connection back in; no non-checked-in GC warnings under `gc.collect()`), with its inventory note.
