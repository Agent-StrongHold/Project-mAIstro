---
inventory-delta:
  packages/maistro-core/tests: +17
---

# 2876: asyncpg `Connection._cancel` never awaited — loop-aware engine cache

Issue #2876 traced the battery's `RuntimeWarning: coroutine 'Connection._cancel'
was never awaited` to its allocation and fixed it. These eight maistro-core
node IDs pin the two mechanisms the fix rests on; none of them encode
garbage-collection timing or wall-clock bounds.

## What the trace showed

`TaskQueue._persist` writes receipts fire-and-forget through
`maistro.memory.store.get_async_session_factory` — an `lru_cache(1)` engine
whose pooled asyncpg connections are bound to the event loop that created
them. Under per-test event loops (pytest-asyncio) the cached pool hands loop
A's connections to loop B: the reuse fails mid-statement with
`RuntimeError: got Future attached to a different loop`, SQLAlchemy
invalidates the connection, and terminating a connection that still carries a
pending command makes asyncpg's protocol spawn `Connection._cancel` on the
connection's *own* loop via `loop.create_task` (asyncpg
`connection.py:_cancel_current_command`). On a closed loop that task can
never be scheduled, so the coroutine is garbage-collected unstarted — the
warning, with every origin ending in SQLAlchemy's
`_terminate_graceful_close` → asyncpg `close` → `_cancel_current_command`.

## The deltas

`packages/maistro-memory` engine-cache tests add five node IDs
(`test_engine_loop_retirement.py`): calls within one loop share the engine;
a closed loop never lends its engine to the next loop; an engine built
outside any loop is retired for the first loop that asks; the session
factory is rebuilt with the engine; and (live-PostgreSQL, skipped without
`MAISTRO_TEST_PG_DSN`) retirement force-terminates the stale engine's idle
connections deterministically instead of leaving them to the garbage
collector — asserted via asyncpg's own `is_closed()`, not via warnings.

`packages/maistro-tasks` receipt-write tests add three node IDs
(`test_receipt_write_unwind.py`), holding `_write_record`'s session unwind to
its cancellation-atomic contract against a stub session: a write cancelled
mid-statement and cancelled *again* while its close is in flight still
checks its connection back in (the re-cancel hole that a teardown sweep or
`drain_persistence` can open); a failed write closes too; the happy path
closes exactly once as `async with` did.

## Round-4 additions (+2, socket-close fallback pins)

Verification against a live PostgreSQL found the retirement fallback's
socket close silently failing on the pythons this repo runs:
`transport.get_extra_info("socket")` returns an `asyncio.trsock.TransportSocket`
wrapper whose disruptive operations — `close()` among them — are banned
(`AttributeError`, no `__getattr__` fallback), so the committed fallback's
`sock.close()` swallowed the error and left the descriptor open (probe:
`fd=6 OPEN` after retirement). Two stub node IDs pin the repaired fallback in
`test_engine_loop_retirement.py`: retirement closes the *raw*
`transport._sock` (marked closed, so no `ResourceWarning: unclosed socket`
can fire when the dead transport is collected), and a re-walk of an already-
retired record still closes the live socket through the wrapper asyncio
caches in `transport._extra["socket"]` (its `_sock` unwrap). Both assert via
`os.fstat`/`socket._closed`/`transport._sock` — no GC or timing dependence.

## Round-8 additions (+5 retirement degenerate-record pins, +2 unwind contract pins)

The merge-queue evaluation of this branch failed the diff-coverage half of the
coverage gate on this change's own lines: the retirement fallback's
degenerate-record arcs (a record without a callable ``terminate``; a
connection without a ``_transport``; a transport that hides no socket) and
``_close_session_across_recancels``'s "close already done" re-raise and
abnormal-exit finally were the only changed arcs no suite reached —
real-connection suites cannot reach them, because a live asyncpg connection
always has a terminate, a transport and a socket. Five stub node IDs in
``test_engine_loop_retirement.py`` pin the fallback's robustness to those
half-shaped records (walk continues, socket handling skipped, reference
cleared, factory stable within one loop, factory None without an engine), and
two stub node IDs in ``test_receipt_write_unwind.py`` pin the unwind helper's
full contract: a close task killed mid-close by a later sweep must re-raise
(not hang the write), and an abnormal exit must cancel the in-flight close
rather than leave it pending — the abandoned-coroutine shape whose collection
spawns the ``Connection._cancel`` warning this issue is about. All seven
assert structure (flags, task state, attribute values); none encode GC or
wall-clock timing.

## End-to-end evidence

The #41 battery neighborhood (`packages/maistro-core/tests/tasks` + the named
hive submission file, one pytest process, scratch PostgreSQL configured,
asyncio debug + coroutine-origin tracking) went from **74 captured
`Connection._cancel` RuntimeWarnings + 25 non-checked-in-connection
SAWarnings** before the fix to **zero of each** after, with the same 916
passing tests (913 pre-existing plus these three unwind tests; the five
engine-cache tests live outside the battery's collection) and a run time
drop from ~226s to ~38s because the cross-loop invalidation retries
are gone.
