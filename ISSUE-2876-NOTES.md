# Issue #2876 investigation

## FIXED THIS ROUND (2026-12-14): the allocation was the loop-bound engine cache; warning eliminated at the battery

Prior rounds reproduced the warning (74 occurrences across the #41 battery
neighborhood, one pytest process, scratch PostgreSQL configured) and captured
the coroutine-origin trace: every occurrence's origin ends in SQLAlchemy
`_terminate_graceful_close` → asyncpg `Connection.close` →
`_cancel_current_command` (asyncpg `connection.py:1713`), where the protocol
spawns `Connection._cancel` on the connection's **own** loop via
`loop.create_task` and the coroutine is garbage-collected unstarted.

### Root cause (empirically pinned this round with instrumented probes)

1. `TaskQueue._persist` writes receipts fire-and-forget through
   `maistro.memory.store.get_async_session_factory` — an `lru_cache(1)`
   engine whose pooled asyncpg connections are bound to the loop that created
   them. Under per-test event loops the cached pool hands loop A's
   connections to loop B: the reuse fails mid-statement with
   `RuntimeError: got Future attached to a different loop`
   (`/tmp/probe2876_v5.log`, `/tmp/probe2876_v6.log`).
2. Terminating such a connection (SQLAlchemy invalidation or GC
   finalization) closes a connection with a pending protocol waiter →
   asyncpg spawns `Connection._cancel` on the dead loop → unstarted
   coroutine → `RuntimeWarning` at the next `gc.collect()`. The companion
   `SAWarning: non-checked-in connection` names the same abandonment when a
   write task dies mid-statement.
3. A second, smaller hole: a re-cancel arriving while a cancelled write's
   `session.close()` is in flight orphans SQLAlchemy's shielded close task,
   which the next sweep cancels mid-close — abandoning the fairy.

### The fix (production, not a warning filter)

- `packages/maistro-core/src/maistro/memory/store.py` — the engine cache is
  now loop-aware: `get_engine()` retires a cached engine whose owning loop
  has closed (force-terminating its idle pooled connections synchronously via
  asyncpg `terminate()`, which aborts the transport without touching protocol
  waiters and therefore cannot spawn `_cancel`), then builds a fresh engine
  for the asking loop. Within a single loop the cache behaves exactly as
  before; concurrent live loops are never retired (ownership changes only
  across loop generations). `get_async_session_factory()` is derived from the
  engine so a retired engine's factory is rebuilt with it;
  `reset_engine_cache()` keeps its contract.
- `packages/maistro-core/src/maistro/tasks/queue.py` — `_write_record`'s
  session unwind is cancellation-atomic (`_close_session_across_recancels`):
  `close()` is driven through a shielded task and the coroutine waits out
  re-cancels until the close itself finishes, so the connection always
  reaches the pool.

### Structural regression tests (inventory note: `docs/testing/inventory-notes/2876-asyncpg-cancel-loop-aware-engine-cache.md`)

- `packages/maistro-core/tests/memory/test_engine_loop_retirement.py`
  (5 tests): engine identity churn across closed loops, stability within one
  loop, no-loop build retirement, factory rebuild, and live-PG force-
  termination asserted via asyncpg `is_closed()` — no GC or timing.
- `packages/maistro-core/tests/tasks/test_receipt_write_unwind.py` (3 tests):
  the cancelled-and-recancelled write still checks its connection back in;
  failure and happy paths close too — stub sessions, no database, no GC.

### Validation (all executed this round)

- Battery neighborhood (`packages/maistro-core/tests/tasks` + named hive
  file, one process, scratch PG `issue2876_trace_80d5479b`, asyncio debug +
  origin tracking): **916 passed, 4 skipped, 37.5s; 0 `Connection._cancel`
  RuntimeWarnings; 0 non-checked-in SAWarnings** (before: 913 passed in
  226s, 74 + 25 of each). Logs: `/tmp/2876-battery-after3.log`.
- `uv run pytest packages/maistro-core/tests/memory packages/maistro-core/tests/tasks -q`
  with live PG: **1997 passed, 10 skipped**.
- Named hive file: **19 passed**.
- `uv run ruff check .` and `uv run ruff format --check .`: exit 0.
- `uv run mypy packages/maistro-core/src`: only the pre-existing
  `maistro_bootstrap.cli` import gap (bootstrap extra not installed in this
  venv; `_install.py` untouched by this change).
- Gates with CI's exact args: radon ratchet 124→124, vulture ledger
  1195→1195, reachability, promotion surface, suite inventory (after the
  +8 note), test-duplicates, doc links, backlog consistency — all exit 0.

### Round 3 re-validation at the merged head (develop synced, `d9f469c09a`)

- The 8 structural tests pass with live PG (`8 passed` — the previously
  skipped live retirement test now runs and passes).
- Battery neighborhood re-run five times in one process at the merged head:
  **916 passed, 4 skipped every time; 0 `Connection._cancel` RuntimeWarnings
  in 3 of 5 runs; 0 `Connection._cancel` RuntimeWarnings of the fixed
  (pool-retirement / session-unwind) allocation in all 5.** Logs:
  `/tmp/2876-battery-merged-head.log`, `/tmp/2876-battery-merged-r{1..5}.log`.
- Two of the five runs surfaced one **unraisable**
  `PytestUnraisableExceptionWarning: Exception ignored in: <coroutine object
  Connection._cancel ...>` each (GC-timing dependent, both GC-attributed to
  `test_workspace_routing.py::test_two_workspaces_produce_runs_in_different_projects[postgres]`,
  which is attribution, not allocation). The coroutine-origin traceback is
  identical in both and is a *different door* from the two the fix controls:
  asyncpg's out-of-band cancel connection — `connection.py:1682 _cancel` →
  `connect_utils.py:1332/1350 _cancel` → `_create_ssl_connection` →
  `loop.create_connection` interrupted by loop shutdown (`GeneratorExit` at
  `await waiter`, then `transport.close()` → `call_soon` → `RuntimeError:
  Event loop is closed`). An in-flight statement cancellation's cancel task
  races event-loop shutdown; it is unreachable from `_write_record` (the
  statement cancel fires inside asyncpg's protocol on the *connection's*
  loop) and from the pool walk (the connection is mid-statement, not idle).
  Same upstream-boundary family as the residual below; rare (2/5 runs under
  `PYTHONASYNCIODEBUG=1`, 0/3 at the pre-sync head `ac3aae03e0` in the
  previous round), versus the deterministic 74-warning poison this fix
  removed. Recorded here as follow-up evidence for the same upstream issue.

### Round 4 (verification round at the same head, `506d013ecc`): the fallback's socket close silently failed — repaired

Verifying the committed fix against a live PostgreSQL exposed a defect in
`_retire_stale_engine`'s socket-close fallback (probe `/tmp/probe2876_sockclose_v4.py`,
`MODE=committed`): on these pythons `transport.get_extra_info("socket")` returns an
`asyncio.trsock.TransportSocket` wrapper whose disruptive operations — `close()` among
them — are banned (plain `AttributeError`, no `__getattr__` fallback; the wrapper class
documents "All potentially disruptive operations (like \"socket.close()\") are banned"). The fallback's `sock.close()` therefore raised, was swallowed as a debug log, and
the descriptor stayed open (`fd=6 OPEN` after retirement) for the garbage collector —
the same unclosed-socket family the retirement walk exists to prevent. In addition,
asyncpg `terminate()` on a closed loop raises `RuntimeError: Event loop is closed`
(caught) before touching the socket, so the fallback was the only closer.

An intermediate uncommitted repair closed the descriptor via `os.close(fd)`: the fd
was closed, but the socket object still believed it was open and warned
`ResourceWarning: unclosed <socket.socket ...>` when finally collected (probe-captured).
The repaired fallback unwraps to the transport's raw `socket.socket` — first
`transport._sock`, then the `_sock` mirrored on the wrapper asyncio caches in
`transport._extra["socket"]` (probe: the cached wrapper still wraps the live fd after
`transport._sock` is cleared) — and calls `socket.close()`, which marks the object
closed and closes the fd in one step. `os.close(fd)` is gone from the module.

Two stub tests pin the fallback (`test_retirement_closes_the_stale_transports_raw_socket`,
`test_retirement_unwraps_the_cached_wrapper_when_the_raw_socket_is_gone`; inventory note
now `+10`): both assert `socket._closed`, `os.fstat(fd)` raising, and
`transport._sock is None` — no GC or timing dependence.

Validation at the repaired head: structural tests 10 passed with live PG (`9 passed,
1 skipped` without); battery neighborhood one process (`PYTHONASYNCIODEBUG=1`, origin
depth 25): **916 passed, 4 skipped, 45.1s, 0 `Connection._cancel` RuntimeWarnings,
0 `unclosed socket`, 0 cross-loop `RuntimeError`** (`/tmp/2876-battery-round4.log`) —
cleaner than round 3, which saw a rare unraisable of the upstream family in 2/5 runs;
memory+tasks with live PG **1999 passed, 10 skipped, 0 fixed-allocation warnings**
(`/tmp/2876-mem-tasks-r4.log`). Gates with CI's exact args: ruff check/format, suite
inventory (21 suites, `+10` note), vulture `packages/*/src --min-confidence 60
--exclude '*/third_party/*'` 1195→1195, radon 124→124, promotion surface,
reachability 1626 modules, doc links, backlog consistency — all exit 0; mypy
`packages/maistro-core/src` only the pre-existing `maistro_bootstrap.cli` import gap.

### Residual (separate upstream defect, documented for follow-up)

A cancellation landing inside SQLAlchemy's connect-event dispatch (after
`asyncpg.connect` returned the Connection, before the pool record finishes —
`_ConnectionRecord.__connect` runs that dispatch outside its `try`) leaks the
connection: asyncpg's `__del__` warns `unclosed connection` at GC. This is
pre-existing in production paths (any cancelled `engine.connect()` can hit
it) and reproducible in isolation with a ~20-line script gating
`PGDialect_asyncpg.setup_asyncpg_json_codec`; it is unreachable from
`_write_record` or the pool walk (the connection never reaches the pool). The
battery now surfaces ~8 of these per run (down from 90 before the
force-termination walk was fixed) — none of them the issue's
`Connection._cancel` warning. File as a separate issue against the
SQLAlchemy boundary.

### Round 5 (develop sync `330ca848` + merged-head re-validation): no production change, all evidence re-proven

The lane driver's named previous block — "develop sync conflict preserved in worktree"
— was real: the worktree carried an in-progress, uncommitted merge of `origin/develop`
`330ca848` (#2898/#2884 stale-baseline gate WIP, 1511 insertions) with one conflicted
`ATTEMPT-RETRO.md`. Resolved per house pattern (this lane's round-4 retro primary, the
#2884 retro appended as appendix 3) and committed `eb5e586bc5`. The merge changed
**nothing under `packages/`** (`git diff --name-only 2b7cccd978 HEAD -- packages/` is
empty), so the round-4 production fix is byte-identical; `quality/` is byte-identical
to `origin/develop` (`git diff --numstat origin/develop HEAD -- quality/` empty — no
ledger row loss on either side), and `origin/develop` remains an ancestor of the branch
after a fresh `git fetch`.

Re-validation at the merged head `eb5e586bc5` (all exit 0 unless noted):

- `uv run ruff check .` / `ruff format --check .` — 8033 files, clean.
- Suite inventory (CI args, none): 21 suites match (41615 identities — includes the
  develop side's 56 new stale-baseline tests and this lane's +10).
- Vulture with CI's exact argv `packages/*/src --min-confidence 60
  --exclude '*/third_party/*'`: 1195→1195 (base `330ca848`, candidate `eb5e586bc5`).
- Reachability: 1628 production modules, 75 unreachable (develop's count — the merge
  added no production modules).
- New develop-side gates on this branch's content: `check-stale-baselines.py
  --inventory quality/stale-baseline-inventory.json` (3 artifacts, unchanged derivation
  paths, matching bytes) and `capture-baseline-provenance.py --mode verify` (all three
  registered artifacts reproduce their derivations) — the #2876 store/queue edits sit
  outside every declared derivation path, so no re-baseline was needed.
- Structural tests with live PG (`maistro:maistro-test@127.0.0.1:5499`,
  `issue2876_trace_80d5479b`): `test_engine_loop_retirement.py` **7 passed** (both
  round-4 socket-close stub tests included).
- Battery neighborhood ×3, one process (`PYTHONASYNCIODEBUG=1`, origin depth 25):
  **916 passed, 4 skipped every run; 0 `Connection._cancel` "never awaited"
  RuntimeWarnings; 0 unclosed sockets; 0 cross-loop errors
  (`/tmp/2876-battery-round5.log`, `-r2`, `-r3`).** Runs 1–2 surfaced one unraisable
  each of the pre-documented upstream family (out-of-band cancel connect vs loop
  shutdown, `connection.py:1682 → connect_utils._create_ssl_connection → GeneratorExit
  → RuntimeError: Event loop is closed`), both GC-attributed to
  `test_workspace_routing.py::test_transitions_reach_a_run_admitted_under_another_workspace[postgres]`
  — a third attribution test across rounds, confirming attribution-not-allocation;
  run 3 had none.
- Memory+tasks with live PG: **1999 passed, 10 skipped, 0 "never awaited", 0 unclosed
  connections** (`/tmp/2876-mem-tasks-r5.log`) — identical to round 4's counts.

CI status: "Container scan + SBOM + cosign: in_progress" remains a hosted pipeline
stage, not a code failure; nothing actionable in-repo.

### Round 6 (verification at `b7493d5be858`): driver checks present and green; debug-instrumentation pitfall pinned

Independent re-verification, no production or test change (`git diff 2b7cccd978 HEAD
-- packages/` still empty):

- The lane driver's promised `check-*.log` files were present in THIS job directory
  and all green (uv sync, ruff check, ruff format --check, targeted pytest 9 passed
  1 skipped, suite inventory ok).
- The named CI failure `coverage (registry + extension suites)` is infra, not code:
  its log ends `##[error]Failed to CreateArtifact: Unable to make request: ENOTFOUND`
  (artifact upload after a successful run), and the failing `Coverage gate` shows
  `coverage-registry-ext: dependency did not succeed` — pure cascade. The job's three
  exact coverage commands pass locally: registry 366 passed, ext-harness 273 passed,
  ext-sdk 147 passed; the branch touches none of the measured sources
  (`git diff --name-only origin/develop HEAD -- packages/maistro-registry
  packages/maistro-ext-harness packages/maistro-ext-sdk` is empty).
- Previous block (develop sync conflict): confirmed resolved — merge `eb5e586bc5`,
  `git merge-base --is-ancestor origin/develop HEAD` true, `git diff --numstat
  origin/develop HEAD -- quality/` empty, worktree clean.
- Battery neighborhood under the **documented** reproduction shape (`PYTHONASYNCIODEBUG=1`
  + `sys.set_coroutine_origin_tracking_depth(25)`, migrated scratch PG):
  **916 passed, 4 skipped, 41.31s, 0 `Connection._cancel` "never awaited", 0
  unraisables, 0 unclosed** (`/tmp/2876-battery-verify-documented.log`); without
  asyncio debug: 916 passed, 4 skipped, 34.53s (`/tmp/2876-battery-verify-r4.log`).
  Memory+tasks+named hive file: **2018 passed, 10 skipped, 0 occurrences of the fixed
  family** (`/tmp/2876-mem-tasks-verify.log`; count grew 1999→2018 from develop-side
  test additions). Gates: vulture CI argv 1195→1195, stale-baselines 3 artifacts ok,
  doc links, backlog consistency — all exit 0.
- **Pitfall for future verifiers**: running the battery with the env var
  `PYTHONTRACEMALLOC=25` (allocation tracing from interpreter start) instead of the
  documented `sys.set_coroutine_origin_tracking_depth(25)` slows the suite ~18x
  (748–954s vs 41s) and deterministically fails 3 settle-window tests in
  `test_runner_cancellation_receipt.py` (`task_cancellation_did_not_settle count=1`
  at the runner's ~5s internal window; the receipt still reconciles, in teardown).
  Three runs confirmed (two on the migrated DB, one on a fresh DB — DB state is not
  the variable). Attribution, not regression: the file passes in isolation; the same
  battery is green at this head under the documented conditions; prior rounds' logs
  show 41–49s batteries (their env never had allocation tracing active). Do not
  misread those 3 failures as a #2876 regression.

## Round 8 (2026-12-15): develop sync `b186f8b8` completed, the named coverage gate's diff-coverage half reproduced locally — real content gap found and fixed

- Previous block resolved: the preserved develop-sync conflict (in-progress merge
  of `origin/develop` `b186f8b8`, #2885 stacked-run decisions) had one conflicted
  file (`ATTEMPT-RETRO.md`) → resolved per house pattern (#2876 round-7 primary,
  L2885 retro as appendix), merge committed `0241bcbe0b`.
  `git merge-base --is-ancestor origin/develop HEAD` true;
  `git diff --numstat origin/develop HEAD -- quality/` empty (ledgers
  byte-identical to develop).
- **The named CI gate failure had a content component, not only the artifact
  cascade.** Reproducing `coverage (publish-set floor + diff coverage)`'s
  diff-coverage half locally with the `coverage-unit` producer's exact argv
  (`coverage run --branch --source=packages/maistro-core/src/maistro -m pytest
  packages/maistro-core/tests --timeout=30 -q`, REQUIRE_AUTH=false,
  MAISTRO_DRY_RUN=1, no PG DSN — the unit job's own env) and
  `scripts/check-diff-coverage.py coverage.xml --base b186f8b8` flagged this
  change's own lines: `memory/store.py` 77.8% of 18 changed branch arcs (need
  80%; partial at the retirement fallback's degenerate-record sides: no callable
  `terminate`, no `_transport`, no socket anywhere) and `tasks/queue.py` 89.5% of
  19 changed lines (need 90%; the unwind helper's close-already-done re-raise and
  abnormal-exit finally). The hosted gate never got to evaluate content — its
  combine step dies first on the producer artifact-upload ENOTFOUND cascade —
  so the gap was invisible to hosted CI and to every prior round's gate list.
- Fixed with 7 stub pins, not gate changes: 5 in `test_engine_loop_retirement.py`
  (retirement skips a record without a usable `terminate`; tolerates a connection
  without a transport; tolerates a transport without a socket; the session
  factory is stable within one loop; the factory is None without an engine) and
  2 in `test_receipt_write_unwind.py` (a close task killed mid-close by a later
  sweep must re-raise, not hang the write; an abnormal exit must cancel the
  in-flight close rather than leave it pending — the abandoned-coroutine shape
  whose collection spawns the `Connection._cancel` warning). Real-connection
  suites cannot reach these arcs — a live asyncpg connection always has a
  terminate, a transport and a socket. Inventory note delta +10 → +17.
- Gate now green under the producer's exact condition: full core leg
  **19699 passed, 1437 skipped, 9 xfailed** (11:57),
  `check-diff-coverage.py coverage.xml --base b186f8b8` → **ok: every measured
  file this change touches is at or above 90% lines / 80% branch arcs** (exit 0).
- Battery neighborhood, one process, documented shape (`PYTHONASYNCIODEBUG=1` +
  origin depth 25, scratch PG `maistro-2876-pg`
  `maistro:maistro-test@127.0.0.1:5499/issue2876_trace_80d5479b`):
  **2025 passed, 10 skipped, 0 "never awaited", 0 unclosed, 0 unraisables**
  (`/tmp/2876-battery-round8-final.log`, 36.67s; the pre-fix round-8 runs before
  the new tests were 2018 passed ×2 with the same 0-0-0 scan —
  `/tmp/2876-battery-round8-m1.log`, `-m2.log`). Structural tests with live PG
  (retirement + both cancellation receipt files): **31 passed**
  (`/tmp/2876-structural-round8-final.log`).
- Gates with CI argv at the final tree: ruff check + format --check (8040
  files), suite inventory 21 suites ok (with the +7 delta recorded), vulture
  `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1195→1195,
  stale-baselines 3 artifacts ok, provenance verify ×3, test-duplicates — all
  exit 0.
- Not locally reproduced: the publish-set 87% floor leg (needs the MinIO-source
  build and all five unit legs + the archive producer); it is an aggregate over
  ~42k publish-set statements, content-insensitive to this branch's ~150 now-
  covered lines. The hosted artifact-upload ENOTFOUND failure remains infra —
  a hosted re-run is required, not a code change.

## Reproduction command shape (unchanged from prior rounds)

Set `MAISTRO_TEST_PG_DSN` and `DATABASE_URL` to a dedicated migrated scratch
database (container `maistro-2876-pg`, port 5499,
`issue2876_trace_80d5479b`); fixtures truncate scratch tables.

```sh
DATABASE_URL=... MAISTRO_TEST_PG_DSN=... PYTHONASYNCIODEBUG=1 \
uv run python -c "import sys, pytest; sys.set_coroutine_origin_tracking_depth(25); raise SystemExit(pytest.main(['packages/maistro-core/tests/tasks', 'packages/hive-conductor/backend/tests/test_workspace_scoped_submission.py', '-q']))"
```

## Round 7 (2026-12-15): develop sync `2d35c37280` completed, fix re-validated at the merged head `491e523b7c`

- Previous block resolved: the preserved develop-sync conflict (in-progress merge
  of `origin/develop` `2d35c37280`, #2905 wallet work) had one conflicted file
  (`ATTEMPT-RETRO.md`) → resolved per house pattern (#2876 round-6 primary,
  #2889 repair-round-3 retro as appendix), merge committed `491e523b7c`.
  `git merge-base --is-ancestor origin/develop HEAD` true;
  `git diff --numstat origin/develop HEAD -- quality/` empty (ledgers
  byte-identical to develop).
- Named CI gate `coverage (registry + extension suites)` re-proven locally with
  CI's exact three legs: registry 366 passed, ext-harness 273 passed, ext-sdk 147
  passed (identical to round 6) — the hosted failure remains the
  `Failed to CreateArtifact: ENOTFOUND` upload step, not the tests.
- Battery neighborhood, one process, documented shape (`PYTHONASYNCIODEBUG=1` +
  origin depth 25, scratch PG): **2018 passed, 10 skipped, 0 "never awaited",
  0 unraisables, 0 unclosed** (run 2, `/tmp/2876-battery-round7-r2.log`, 66.18s);
  run 1 of the same head/env (`/tmp/2876-battery-round7.log`, 57.44s) matched on
  all fixed-family counts (0 "never awaited", 0 unclosed) but surfaced **4
  unraisables of the documented upstream family** (`connection.py:1682 _cancel`
  → `_create_ssl_connection` → `GeneratorExit` at loop shutdown, GC-attributed
  to `test_workspace_routing.py::test_two_workspaces_produce_runs_in_different_projects[postgres]`).
  Same head, same env, same tests — only GC timing differs (4 → 0), which is the
  exact intermittency the notes already record for this pre-existing upstream
  race (round 3: 2/5 runs; round 5 log: 2–4; round 6: 0). The deterministic
  74-warning poison the fix removed stays at 0 in every run.
- Structural tests with live PG: `test_engine_loop_retirement.py` +
  `test_runner_cancellation_receipt.py` + `test_cancel_receipt_1242.py` —
  **26 passed** (`/tmp/2876-structural-round7.log`). Gates with CI argv: ruff
  check/format (8037 files), suite inventory 21 suites ok, vulture
  `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1195→1195,
  stale-baselines 3 artifacts ok, provenance re-derivation verified ×3,
  ratchet-provenance 60 consumers, doc links, backlog — all exit 0.

### Round 9 (develop sync to current `eebe672ba4` + full re-validation at the merged head): conflict resolved, every acceptance evidence re-proven at `5e5dbb9594`

The worktree held an in-progress, uncommitted merge of `origin/develop`
`0857318467` with exactly one conflicted file (`ATTEMPT-RETRO.md`, UD: ours
modified, theirs deleted). Committed that resolution (`e0ec454283`), then a
fresh fetch showed develop had advanced to `eebe672ba4` (#3162–#3186 dep bumps
+ #2966 research docs); merged it (`5e5dbb9594`), resolving the new add/add
conflict on `ATTEMPT-RETRO.md` per house pattern (round-8 retro primary, the
L2966 retro as appendix). `git merge-base --is-ancestor origin/develop HEAD`
true; `git diff --numstat origin/develop HEAD -- quality/` empty (ledgers
byte-identical to develop, 0 rows lost); the develop sync touched none of the
#2876 files (`git diff --cached --stat` over the seven was empty at merge
time), so the production fix is byte-identical to round 8's validated content.
No `check-*.log` files existed in this round's job directory (driver claim
unverifiable; recorded, not guessed) — all checks below executed in-lane.

Re-validation at `5e5dbb9594` (all exit 0 unless noted):

- `uv run ruff check .` / `ruff format --check .` — clean.
- Structural tests with live scratch PG (`maistro-2876-pg:5442`, `issue2876_r9`,
  migrated through r080; all three DSN env vars set): the 17 structural tests —
  **17 passed** (`test_engine_loop_retirement.py` 12 + `test_receipt_write_unwind.py` 5,
  including the live-PG force-termination test that skips without `MAISTRO_TEST_PG_DSN`).
- Battery neighborhood, one process, documented shape (`PYTHONASYNCIODEBUG=1` +
  `sys.set_coroutine_origin_tracking_depth(25)`, `packages/maistro-core/tests/tasks`
  + named hive file): **925 passed, 1 skipped, RC 0** — ×2 runs (54.49s, 47.53s),
  both with **0 `Connection._cancel` occurrences, 0 "never awaited", 0
  unraisables, 0 unclosed, 0 non-checked-in** (`/tmp/2876-battery-r9.log`, `-r9-2.log`;
  the only printed warning is the unrelated anyio `CallSpec2` deprecation).
- Coverage-unit producer's exact core-leg argv (`PYTHONPATH` four-package
  prepension, `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1`, `coverage run --branch
  --source=packages/maistro-core/src/maistro -m pytest packages/maistro-core/tests
  --timeout=30 -q`, no PG DSN): **21043 passed, 1507 skipped, 9 xfailed, RC 0,
  23:01** (`/tmp/2876-coverage-core-r9.log`) → `coverage xml` → **diff-coverage
  gate vs the real base `origin/develop`: exit 0** — "every measured file this
  change touches is at or above 90% lines / 80% branch arcs" (the two test
  files exempt by declaration). This is the branch's own changed-file proof
  prior retros flagged as missing; re-proven at the new base.
- Gates with CI argv: vulture `packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` 1256→1256, suite inventory 21 suites ok, radon
  122→122, doc links, backlog consistency, test-duplicates 0, stale-baselines
  3 artifacts ok, provenance verify (reachability/model-egress/golden manifest
  reproduce) — all exit 0.
