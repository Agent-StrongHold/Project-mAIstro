# ATTEMPT-RETRO — #2876 (L2876) round 3: develop sync resolved, fix re-verified at merged head

## What I tried
- Resumed the lane at `ac3aae03e0` (allocation fix already committed). The worktree held a
  mid-merge develop sync (MERGE_HEAD `0d811a2355`, one conflicted file) — resolved per house
  pattern (`ATTEMPT-RETRO.md`: #2876 retro primary, #2886 round as verbatim appendix) and
  committed `5c5cf1359e`; then fetched and merged `origin/develop` `09ad85d61e` (epic-#2889
  slice-plan docs; its retro as appendix 2) and committed `d9f469c09a`. Branch 5 ahead /
  0 behind origin/develop; `git diff --numstat origin/develop -- quality/` = 0 rows (no
  ledger drift); worktree clean between steps.
- Re-validated the #2876 fix at the merged head: `uv run ruff check .` / `ruff format --check .`
  (8026 files), `check-suite-inventory.py` (21 suites match the +8 note), `check-doc-links.py`,
  `check-backlog-consistency.py`, vulture `packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` 1195→1195, radon 124→124, promotion surface ok, reachability
  1626 modules — all exit 0 with CI's exact args; `mypy packages/maistro-core/src` 926 files,
  only the pre-existing `maistro_bootstrap.cli` import gap.
- Ran the 8 structural regression tests (stub-only: 7 passed + 1 PG-skip; with the scratch
  PostgreSQL `maistro-2876-pg:5499/issue2876_trace_80d5479b`: **8 passed** — the live
  force-termination retirement test included).
- Ran the reproduction battery five times in ONE process (`packages/maistro-core/tests/tasks`
  + the named hive submission file, `PYTHONASYNCIODEBUG=1`, coroutine-origin depth 25) and the
  memory+tasks suites with live PG; updated `ISSUE-2876-NOTES.md` with a round-3 section
  recording the results and a newly observed rare residual.

## What worked
- The allocation fix holds at the merged head: battery **916 passed, 4 skipped in all 5 runs**
  (was 913 in 226s with 74 warnings before the fix; `/tmp/2876-battery-after3.log` shows 0
  `Connection._cancel` RuntimeWarnings at `ac3aae03e0`), memory+tasks with live PG
  **1997 passed, 10 skipped** — identical to the pre-sync post-fix numbers, so the develop
  merge did not disturb the fix. No `filterwarnings`/`simplefilter` in the fix's `.py` diff.
- Two-merge develop-sync resolution preserved every lane's retro and synced fully with zero
  quality-ledger drift (numstat 0 rows both times).

## What didn't
- The driver's promised `check-*.log` files are absent from the job directory (only
  dispatch-context.json / events.jsonl / manifest.json / state.json); the deterministic
  checks were re-run locally instead, all green.
- 2 of 5 battery runs surfaced **one unraisable** `Exception ignored in: <coroutine object
  Connection._cancel ...>` each — asyncpg's out-of-band cancel connection
  (`connection.py:1682 _cancel` → `connect_utils._cancel` → `loop.create_connection`)
  racing event-loop shutdown (`GeneratorExit`/`RuntimeError: Event loop is closed`).
  GC-timing dependent (0/3 runs at the pre-sync head), same upstream-boundary family,
  unreachable from `_write_record` or the pool walk; documented with the full traceback in
  `ISSUE-2876-NOTES.md` as follow-up evidence. Cannot file the upstream issue (no GitHub
  mutations from this lane).

## What might work next
- File the upstream issue for the out-of-band cancel-connect vs loop-shutdown race (round-3
  section of `ISSUE-2876-NOTES.md` has the traceback), together with the already-documented
  SQLAlchemy connect-dispatch leak.
- Reuse container `maistro-2876-pg` (port 5499, db `issue2876_trace_80d5479b`) for any
  re-validation; fixtures truncate their scratch tables.

## Historical appendices (full texts preserved in git history at the cited commits)
- **#2876 round 2** (`ac3aae03e0`): allocation fix — loop-aware engine cache in
  `memory/store.py` + cancellation-atomic receipt-write unwind in `tasks/queue.py`; 8
  structural tests + inventory note; battery 74→0 warnings.
- **#2886 round** (`0d811a2355`): run-scoped approval refusal guard in
  `capabilities/governed_invocation.py` + ADR-121426-1c9d (Proposed) + 4 refusal tests.
- **#2889 round** (`09ad85d61e`): epic-#2889 wallet-economy slice plan (7 slices,
  `docs/planning/epic-2889-slices.{md,json}`) + salvage repair round 2.
