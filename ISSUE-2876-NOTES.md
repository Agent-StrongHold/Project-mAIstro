# Issue #2876 investigation

## RESOLVED THIS ROUND (2026-12-14, follow-up round): warning reproduced, coroutine-origin trace captured

Prior rounds ran the named file and the two PG admission suites in isolation and a bounded traced slice of the full hive suite (7%, no PG configured). Both missed the warning. This round ran the **#41 battery neighborhood** — the whole `packages/maistro-core/tests/tasks` directory (898 tests) plus the named hive file, **one pytest process, suite order** — with the DB configured (`DATABASE_URL` + `MAISTRO_TEST_PG_DSN` on the lane's migrated scratch PostgreSQL, issue2876_trace_80d5479b), `PYTHONASYNCIODEBUG=1` and `sys.set_coroutine_origin_tracking_depth(25)` (no tracemalloc: cheap locate pass, as the prior retros prescribed):

```sh
PYTHONPATH=/tmp PYTHONASYNCIODEBUG=1 \
MAISTRO_TEST_PG_DSN=... DATABASE_URL=... timeout 1200 \
uv run python -c "import sys, pytest; sys.set_coroutine_origin_tracking_depth(25); raise SystemExit(pytest.main(['packages/maistro-core/tests/tasks','packages/hive-conductor/backend/tests/test_workspace_scoped_submission.py','-q','-p','maistro2876_locator']))"
```

Result: **913 passed, 4 skipped in 226s**, and **74 captured `RuntimeWarning: coroutine 'Connection._cancel' was never awaited`** across 14 battery files (test_admission.py 16, test_attempt_execution.py 19, test_cancel_receipt_1242.py 5, test_idempotency.py 8, ...), each with the full coroutine-origin traceback. Log: `/tmp/2876-battery-locate.log`.

### The captured origin (the trace the issue asked for)

Every occurrence's origin ends in the same three frames:

```
File ".../sqlalchemy/dialects/postgresql/asyncpg.py", line 912, in _terminate_graceful_close
    await self._connection.close(timeout=2)
File ".../asyncpg/connection.py", line 1536, in close
    await self._protocol.close(timeout)
File ".../asyncpg/connection.py", line 1713, in _cancel_current_command
    self._cancel(waiter, cancel_waiter)))
```

Companion evidence in the same run: `SAWarning: The garbage collector is trying to clean up non-checked-in connection <AdaptedConnection <asyncpg.connection.Connection ...>> which will be terminated.`

### Mechanism (all steps evidence-backed)

1. `TaskQueue._persist` (queue.py:611-641) schedules fire-and-forget receipt writes through `maistro.memory.store.get_async_session_factory` — an `functools.lru_cache(maxsize=1)` engine built from whatever `DATABASE_URL`/`DB_*` was configured at first use. The hive suite's autouse `_no_inherited_database` scrubs the env per test but cannot evict this cache.
2. When the owning event loop dies with a write still in flight (test teardown via pytest-asyncio `Runner.close` → `_cancel_all_tasks`, or production loop death without a drain), the write task is destroyed pending: its coroutine stays suspended inside `session.merge`, the `async with factory() as session` unwind never runs, and the SQLAlchemy pooled connection is abandoned mid-query.
3. A later GC pass finalizes the abandoned connection: SQLAlchemy `_finalize_fairy` warns (the SAWarning) and terminates it via `_terminate_graceful_close` → asyncpg `Connection.close()`. Closing a connection with a pending command makes the protocol spawn `create_task(con._cancel(...))` (asyncpg connection.py:1711-1713).
4. The loop stops before that task's first step (shutdown callbacks batch ahead of it), so the `_cancel` coroutine is GC'd unstarted → the RuntimeWarning. That is why the warning surfaces at *later* tests (GC-time attribution) and why isolated runs never saw it: without a configured DB the factory is `None` and no asyncpg connection exists at all.

### Minimal reproduction (3 tests, one process, 2.7s — `/tmp/probe2876_chain.py`)

test A sets `DATABASE_URL` to a live migrated PG and touches the engine cache (poison); test B is the exact named-test shape (`TaskQueue.submit` + instant return, no drain); test C runs `gc.collect()`. The warnings summary shows the identical `Connection._cancel` origin trace from test C's GC — chain proven end to end.

### Allocation root and fix decision (open, architecture-level)

The allocation to fix is the abandoned non-checked-in pooled connection — not the asyncpg coroutine, not a warning filter. The fire-and-forget write machinery (ADR-018, drain ownership per #849 in `TaskQueue.drain_persistence`) already reaps cancellations on graceful shutdown; the residual hole is a write destroyed pending with its loop (or re-cancelled mid-unwind, e.g. `TaskRunner._settle_cancelled`'s second `cancel()` landing inside the session `__aexit__`). Candidate repairs, in order of blast radius: (a) harden the write unwind so the session close cannot be interrupted by a second cancellation (shield `session.__aexit__` in `_write_record`); (b) make `_settle_cancelled` await the first unwind instead of re-cancelling; (c) suite fixtures reset the engine cache between tests. A regression test must not encode GC timing; it needs a structural pin (e.g. asserting a cancelled write checks its connection back in) — it was not added this round for lack of validation budget; adding one requires an inventory note.

## Frozen scope
- One item: #2876 at c8580af36f82d78cbc152863e49daeb70638d924.
- Inspect the named workspace submission test, hive backend fixtures/local backend lifecycle, PG admission tests, and relevant execution/lifecycle ADRs.
- Attempt coroutine-origin tracing under the full hive backend ordering; no production asyncpg changes without an allocation traceback.
- Deliver investigation evidence and ATTEMPT-RETRO.md; add a regression test/inventory note only if an actual defect is located.

## Initial evidence
- `git log --oneline -20`, `git diff --stat`, `git status --short`: exact assigned head, clean tree, no prior lane implementation to salvage.
- Dispatch issue body explicitly says the warning is unreproduced and forbids production asyncpg changes without the traceback.
- Supplied repeated retros describe #2827 fusion changes, not #2876. Assumption: these are mismatched historical evidence, not scope authorization. Do not repeat that approach.
- Job directory has no check-*.log files at initial inspection; no driver validation available to trust.
- `uv sync --locked --extra dev`: exit 0.
- Read accepted ADR-081426-1f7c: runtime owns cancellation/lifecycle mechanics, not persistence policy. No execution-authority changes are proposed.
- LocalTaskBackend.submit delegates to TaskQueue; stop delegates to TaskRunner.stop. Named test submits but never starts/stops the runner. This is a hypothesis only, not evidence of an asyncpg defect.
- Existing container `maistro-2876-pg` is available on localhost:5499; do not alter shared containers. Full hive tracing is the next bounded validation.
- Named file with `PYTHONASYNCIODEBUG=1`, `-X tracemalloc=25`, coroutine-origin depth 25, RuntimeWarning and PytestUnraisableExceptionWarning as errors: **19 passed in 83.38s** (`/tmp/2876-named-trace.log`). This does not reproduce the reported warning and does not prove the full-suite ordering.
- Full hive backend ordering used the same instrumentation, bounded by `timeout --signal=INT --kill-after=30s 900s`. Exit **137** after timeout escalation; run incomplete (progress reached 7%, 487 passed, 4 failed, 22 warnings in 872.83s per interrupted summary). Log: `/tmp/2876-full-hive-trace.log`. Unrelated unawaited `Agent._deny_unauthorizable_tool` warnings were caught at `packages/maistro-core/src/maistro/agents/base.py:1011`; do not repair these under #2876. No Connection._cancel traceback captured so far. Other failures were scan HTTP 503 instead of 413 after its time budget expired, and a million-row fixture's synchronous writer timeout under heavy tracing (see log lines 275 and 296). Runtime versions: asyncpg 0.32.0, pytest-asyncio 1.4.0.
- `uv run ruff check .` and `uv run ruff format --check .`: both exit 0 (`/tmp/2876-ruff.log`, `/tmp/2876-format.log`). Documentation-only work does not change test inventory; no tests added.
- Created a dedicated scratch database `issue2876_trace_80d5479b` in existing container `maistro-2876-pg` (port 5499), without changing existing databases. `uv run alembic upgrade head` reached 076, exit 0. Scratch database retained for follow-up.
- In one pytest process, the named foreign-task test followed by `packages/maistro-core/tests/tasks/test_pg_admission_atomicity_live.py` and `packages/maistro-core/tests/tasks/test_pg_admission_takeover_between_claim_and_bind.py`: **6 passed in 42.57s**, no skips, same 25-frame tracing/error instrumentation (`/tmp/2876-pg-trace.log`). This exercises real PG joint commit/rollback/takeover wiring, but is not the unknown original #41 battery ordering.

## Reproduction command shape

Set `MAISTRO_TEST_PG_DSN` and `DATABASE_URL` to a dedicated migrated scratch database for live-PG validation (fixtures truncate scratch tables). Do not use a shared application database. No credentials belong in this document.

```sh
PYTHONASYNCIODEBUG=1 uv run python -X tracemalloc=25 -W error::RuntimeWarning - <<'PY'
import sys
import pytest
sys.set_coroutine_origin_tracking_depth(25)
raise SystemExit(pytest.main([
    'packages/hive-conductor/backend/tests',
    '-q', '-W', 'error::RuntimeWarning',
    '-W', 'error::pytest.PytestUnraisableExceptionWarning',
]))
PY
```

The named-file run substitutes `packages/hive-conductor/backend/tests/test_workspace_scoped_submission.py`. The combined PG run substitutes, in order, that file's `::test_the_local_backend_yields_no_events_for_a_foreign_task` and the two PG files above. Full-suite execution wrapped the command in a 900-second timeout with SIGINT and 30-second kill escalation.

## Acceptance and handoff
- Coroutine-origin capture for **Connection._cancel**: **UNVERIFIED**, not reproduced in completed targeted runs; full suite incomplete.
- Fix the actual allocation, not the symptom: **BLOCKED** pending that trace. No production, warning-filter, scheduler, ledger, or authorization changes made.
- No new regression test claimed; existing tests were validation probes only. No inventory delta.
- Next: run the full traced suite with a substantially larger budget on an idle runner, or obtain the exact original #41 process ordering. A lower-cost full pass with origin depth 25 and allocation depth 1 may locate a failing neighborhood first, but is not equivalent to the requested 25-frame allocation trace. Keep unrelated authorization and timing failures separate.
- Checkpoint: checked 1 issue; completed repair 0; skipped 0; unresolved 1 (missing warning reproduction). Do not infer readiness from the targeted passes.
- The pre-existing root retrospective describes #2827; its full text remains at starting commit c8580af36f82d78cbc152863e49daeb70638d924:ATTEMPT-RETRO.md. This attempt replaces that handoff with issue-specific evidence.
