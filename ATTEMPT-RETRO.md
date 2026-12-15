# ATTEMPT-RETRO — #2876 (L2876) round 4: verify + repair the retirement socket-close fallback, committed

## What I tried
- Salvaged the uncommitted `store.py` edit (present at head `506d013ecc`, never committed by
  round 3's rate-limited run). Probed its premise against a live pooled connection
  (`/tmp/probe2876_sockclose_v4.py` on `maistro-2876-pg:5499/issue2876_trace_80d5479b`):
  the committed fallback's `sock.close()` hits `asyncio.trsock.TransportSocket`, which
  *bans* `close()` (`AttributeError`, swallowed) — the descriptor stayed open; asyncpg
  `terminate()` on a dead loop raises before touching the socket, so the fallback was the
  only closer. The salvaged `os.close(fd)` repair closed the fd but left
  `sock._closed=False` → probe-captured `ResourceWarning: unclosed <socket.socket ...>`.
- Repaired the fallback evidence-first (`packages/maistro-core/src/maistro/memory/store.py`):
  unwrap to the raw `socket.socket` (`transport._sock`, else the `_sock` mirrored on the
  wrapper asyncio caches in `transport._extra["socket"]` — probe-verified the cached
  wrapper still wraps the live fd after `_sock` is cleared) and `close()` that; dropped
  `os.close` + the `os` import. Added 2 stub regression tests
  (`packages/maistro-core/tests/memory/test_engine_loop_retirement.py`: raw-socket close +
  re-walk-through-cached-wrapper, asserting `os.fstat`/`_closed`/`transport._sock` — no GC
  or timing); inventory note `+8 → +10` with a round-4 section; `ISSUE-2876-NOTES.md`
  round-4 section added.
- Validated: `uv run ruff check .` / `ruff format --check .` (8026 files) exit 0;
  structural tests `10 passed` with live PG (`9 passed, 1 skipped` without);
  battery neighborhood one process (`PYTHONASYNCIODEBUG=1`, origin depth 25)
  **916 passed, 4 skipped, 45.1s, 0 `Connection._cancel` RuntimeWarnings, 0
  `unclosed socket`, 0 cross-loop errors** (`/tmp/2876-battery-round4.log`);
  memory+tasks live PG **1999 passed, 10 skipped** (`/tmp/2876-mem-tasks-r4.log`);
  suite inventory with CI's exact args (no args) — 21 suites match with the `+10` note;
  vulture `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1195→1195;
  radon 124→124; promotion surface; reachability 1626 modules; doc links; backlog
  consistency — all exit 0. `mypy packages/maistro-core/src`: only the pre-existing
  `maistro_bootstrap.cli` import gap.

## What worked
- Probing before believing: both the committed code (silent fd leak via banned-close
  wrapper) and the salvage (fd closed but ResourceWarning at GC) were wrong in a
  complementary way; the unwrap-and-`socket.close()` repair fixes both, and the battery
  run is cleaner than round 3 (0 warnings of any observed allocation vs 2/5 rare
  unraisables). The scratch DB and container from prior rounds were reusable as-is.
- Suite-inventory delta flow: note edit → gate passes with CI's exact args.

## What didn't
- The driver's promised `check-*.log` files are again absent from THIS job directory
  (only dispatch-context.json / events.jsonl / manifest.json / prompt.txt / state.json);
  the deterministic checks were re-run locally instead, all green. Prior verify job
  `45430bc0…` does contain its `check-*.log` files (all returncode 0, MERGE-READY).
- First test draft had two structure bugs (fake pool one nesting level short;
  fake `get_extra_info` reading the cleared `_sock`) — fixed after the probes showed
  asyncio caches the wrapper in `_extra` at construction, which the fake now mirrors.

## What might work next
- Develop-sync status (decision recorded): the previous block "develop sync conflict
  preserved in worktree" was already resolved in branch history (merges `5c5cf1359e`,
  `d9f469c09a`; no UU files, no conflict markers). Local `origin/develop` has since
  advanced one commit to `330ca848` (#2898, another lane's WIP stale-baseline gate,
  1511 insertions incl. its own tests/workflow edits). NOT merged here: foreign WIP
  scope, new failure surface unrelated to #2876, and the prior verify driver
  (`45430bc0…`) verified MERGE-READY against `09ad85d61e`. A future lane should
  merge `330ca848` deliberately and re-run its new gate on this branch's content.
- File the upstream issues (cannot from this lane): (a) asyncpg out-of-band cancel
  connection vs loop-shutdown race (`connection.py:1682` traceback in the round-3
  section of `ISSUE-2876-NOTES.md`; still seen once as an unraisable in the memory+tasks
  run, exit 0); (b) SQLAlchemy connect-dispatch cancellation leak (residual section).
- CI "Container scan + SBOM + cosign: in_progress" is a pipeline stage, not a code
  failure; nothing to fix locally.

## Historical appendices (full texts preserved in git history at the cited commits)
- **Round 3** (`506d013ecc`): develop sync resolved (`5c5cf1359e`, `d9f469c09a`),
  fix re-validated at merged head, 8 structural tests + battery 5x.
- **Round 2** (`ac3aae03e0`): allocation fix — loop-aware engine cache in
  `memory/store.py` + cancellation-atomic receipt-write unwind in `tasks/queue.py`;
  8 structural tests + inventory note; battery 74→0 warnings.
- **#2886 round** (`0d811a2355`): run-scoped approval refusal guard + ADR-121426-1c9d.
- **#2889 round** (`09ad85d61e`): epic-#2889 slice plan + salvage repair round 2.
