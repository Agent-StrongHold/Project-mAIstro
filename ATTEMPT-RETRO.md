# ATTEMPT-RETRO — #2876 (L2876) round 6: verification at `b7493d5be858` — driver checks green, CI failure pinned to infra, instrumentation pitfall documented

## What I tried
- Read THIS round's driver `check-*.log` files (present for the first time): uv sync,
  ruff check, ruff format --check, targeted pytest (9 passed 1 skipped), suite
  inventory — all green. Verified the develop-sync previous block: merge `eb5e586bc5`
  committed, `git merge-base --is-ancestor origin/develop HEAD` true,
  `git diff --numstat origin/develop HEAD -- quality/` empty, worktree clean.
- Pinned the named CI failure `coverage (registry + extension suites)`: its log ends
  `##[error]Failed to CreateArtifact: Unable to make request: ENOTFOUND` (artifact
  upload after the run succeeded); the `Coverage gate` failure is
  `coverage-registry-ext: dependency did not succeed` — cascade. Re-ran the job's
  three exact coverage commands locally: registry 366, ext-harness 273, ext-sdk 147
  passed; branch touches none of the measured sources.
- Re-proved the #2876 acceptance battery at this head: documented reproduction shape
  (`PYTHONASYNCIODEBUG=1` + `sys.set_coroutine_origin_tracking_depth(25)`) →
  **916 passed, 4 skipped, 41.31s, 0 `Connection._cancel` "never awaited", 0
  unraisables, 0 unclosed**; without debug 916/4 in 34.53s; memory+tasks+named hive
  file **2018 passed, 10 skipped, 0 occurrences of the fixed family**. Targeted
  structural tests with live PG (container `maistro-2876-pg`, DSN
  `maistro:maistro-test@127.0.0.1:5499/issue2876_trace_80d5479b`): 10 passed. Gates:
  vulture CI argv 1195→1195, stale-baselines 3 artifacts ok, doc links, backlog —
  all exit 0. No warning filter anywhere in the packages/ diff (verified).
- Diagnosed 3 deterministic failures I initially induced: running the battery with
  env `PYTHONTRACEMALLOC=25` (allocation tracing from interpreter start) instead of
  the documented coroutine-origin tracking slows it ~18x (748–954s vs 41s) and blows
  the ~5s settle windows in `test_runner_cancellation_receipt.py`
  (`task_cancellation_did_not_settle count=1`; receipt reconciles in teardown).
  3/3 runs — two on the migrated DB, one on a fresh DB. Documented in
  ISSUE-2876-NOTES.md round 6 so future lanes do not misattribute.

## What worked
- The prior logs left in `/tmp` (`2876-battery-round5*.log`: 41–49s batteries) were
  the key evidence: they proved prior "debug" runs never had allocation tracing
  active, isolating my flags as the delta and exonerating the branch.
- All driver checks this round were real, present, and reproducible locally.

## What didn't
- My first three battery runs used an undocumented heavier instrumentation env and
  cost ~40 min on 3 misattributed-looking failures — the documented command in
  ISSUE-2876-NOTES.md is the right one.

## What might work next
- Nothing blocks in-repo: fix committed, develop-synced, re-verified end to end; the
  ENOTFOUND artifact-upload failure needs a hosted CI re-run, not a code change.
- Upstream follow-ups stand (cannot be filed from this lane): asyncpg out-of-band
  cancel vs loop-shutdown race (`connection.py:1682`) and the SQLAlchemy
  connect-dispatch cancellation leak (residual section of ISSUE-2876-NOTES.md).

## Historical appendices (full texts preserved in git history at the cited commits)
- **Round 5** (`b7493d5be8`, retro committed at that head): develop sync `330ca848`
  completed (`eb5e586bc5`), merged-head re-validation, all evidence re-proven;
  #2884 round-2 retro as appendix 3.
- **Round 4** (`2b7cccd978`): retirement fallback's socket close repaired (raw
  `transport._sock` unwrap); 2 stub regression tests; battery 916/4, 0 warnings.
- **Round 3** (`506d013ecc`): develop sync resolved (`5c5cf1359e`, `d9f469c09a`),
  fix re-validated at merged head, 8 structural tests + battery ×5.
- **Round 2** (`ac3aae03e0`): allocation fix — loop-aware engine cache in
  `memory/store.py` + cancellation-atomic receipt-write unwind in `tasks/queue.py`;
  8 structural tests + inventory note; battery 74→0 warnings.
- **#2886 round** (`0d811a2355`): run-scoped approval refusal guard + ADR-121426-1c9d.
- **#2889 round** (`09ad85d61e`): epic-#2889 slice plan + salvage repair round 2.
- **#2889 repair round 3** (`2d35c37280`, on `origin/develop`): wallet-balance
  replay fix re-validated with CI-argv gates at `28fbc3e8bd` (all green; suite
  inventory 21128), reachability re-captured via the #2884 adapter.
