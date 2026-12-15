# ATTEMPT-RETRO — #2876 (L2876) round 7: develop sync `2d35c37280` completed, fix re-validated at merged head `491e523b7c`

## What I tried
- Snapshot: one item — complete the preserved develop-sync conflict. The worktree
  held an in-progress merge of `origin/develop` `2d35c37280` (#2905 wallet work)
  with exactly one conflicted file (`ATTEMPT-RETRO.md`); the staged wallet files
  were develop's own auto-merged content. Verified `origin/develop` still equals
  MERGE_HEAD after fetch, resolved the conflict per house pattern (#2876 round-6
  primary, #2889 repair-round-3 retro as appendix), committed the merge
  `491e523b7c`; `git merge-base --is-ancestor origin/develop HEAD` true;
  `git diff --numstat origin/develop HEAD -- quality/` empty.
- Re-proved the named CI gate `coverage (registry + extension suites)` locally
  with CI's exact three legs (grepped from quality.yml): registry 366 passed,
  ext-harness 273 passed, ext-sdk 147 passed — identical to round 6.
- Battery neighborhood ×2, one process, documented shape (`PYTHONASYNCIODEBUG=1`
  + `sys.set_coroutine_origin_tracking_depth(25)`, scratch PG
  `maistro:maistro-test@127.0.0.1:5499/issue2876_trace_80d5479b`):
  2018 passed, 10 skipped both runs (57.44s / 66.18s); 0 "never awaited",
  0 unclosed, 0 unraisables in run 2; run 1 matched every fixed-family count but
  surfaced 4 unraisables of the documented upstream family.
- Structural tests with live PG (engine-loop retirement + both cancellation
  receipt files): 26 passed. Gates with CI argv: ruff check + format --check
  (8037 files), suite inventory (21 suites), vulture 1195→1195, stale-baselines
  `--inventory quality/stale-baseline-inventory.json` 3 artifacts ok,
  `capture-baseline-provenance.py --mode verify` ×3 verified,
  ratchet-provenance 60 consumers, doc links, backlog consistency — all exit 0.

## What worked
- Treating the incoming merge as the lane's own previous block: only the retro
  conflicted, so the house pattern (ours-primary + compressed appendix) applied
  cleanly; the merge commit preserved develop's #2905 work and the ledgers
  byte-identical.
- Two-run battery at identical head/env isolated GC timing as the only variable
  for the upstream unraisables (4 → 0), corroborated by prior logs: round 5's
  log (`/tmp/2876-battery-round5.log`, pre-merge head) shows the identical
  `connection.py:1682` traceback, round 6's shows 0 — the intermittency the
  notes already document (ISSUE-2876-NOTES.md, upstream residual section).
- The fixed family stayed at 0 in every run: the deterministic
  `RuntimeWarning: coroutine 'Connection._cancel' was never awaited` poison
  (74×) remains eliminated at the merged head.

## What didn't
- Run 1's 4 `PytestUnraisableExceptionWarning`s looked like a merge regression
  until compared against round 5's logs and re-run (0 in run 2): the traceback
  goes through asyncpg's out-of-band cancel *connect* path
  (`connection.py:1682 → connect_utils._cancel → _create_ssl_connection →
  GeneratorExit`), a different door from the two the fix controls — same
  conclusion as rounds 3 and 5.
- `uv run python scripts/check-stale-baselines.py` without `--inventory` exits
  with "error: the following arguments are required"; CI passes
  `--inventory quality/stale-baseline-inventory.json` (quality.yml:2045).
- The hosted CI gate stays red on infra: `Failed to CreateArtifact: ENOTFOUND`
  on artifact upload after the run succeeded; the Coverage gate failure is the
  `dependency did not succeed` cascade. Not fixable from this lane.

## What might work next
- Nothing blocks in-repo: fix committed, develop synced through `2d35c37280`,
  all gates green at `491e523b7c`. The ENOTFOUND artifact-upload failure needs a
  hosted CI re-run, not a code change.
- Upstream follow-ups stand (cannot be filed from this lane): asyncpg
  out-of-band cancel connection vs loop-shutdown race (`connection.py:1682`) and
  the SQLAlchemy connect-dispatch cancellation leak (residual section of
  ISSUE-2876-NOTES.md). The round-7 run-1 log (`/tmp/2876-battery-round7.log`)
  is a fresh corpus instance for that filing.

---
Appendix — earlier retros on this file, full text in git history:
- **Round 6** (`37fe933b77`): verification at `b7493d5be8` — driver checks
  green, coverage CI failure pinned to artifact-upload infra,
  PYTHONTRACEMALLOC settle-window pitfall documented; #2889 repair-round-3
  retro absorbed as appendix during this round's merge.
- **Round 5** (`b7493d5be8`): develop sync `330ca848` completed (`eb5e586bc5`),
  merged-head re-validation, all evidence re-proven.
- **Round 4** (`2b7cccd978`): retirement fallback's socket close repaired (raw
  `transport._sock` unwrap); 2 stub regression tests; battery 916/4, 0 warnings.
- **Round 3** (`506d013ecc`): develop sync resolved, fix re-validated at merged
  head, 8 structural tests + battery ×5.
- **Round 2** (`ac3aae03e0`): the fix — loop-aware engine cache in
  `memory/store.py` + cancellation-atomic receipt-write unwind in
  `tasks/queue.py`; 8 structural tests + inventory note; battery 74→0 warnings.
- **#2886 round** (`0d811a2355`): run-scoped approval refusal guard.
- **#2889 rounds** (`09ad85d61e`, `2d35c37280`): slice plan; wallet-balance
  repair round 3 re-validated with CI-argv gates at `28fbc3e8bd`.
- **L2885 stacked-run decisions round** (develop `b186f8b8`): resolved the
  preserved develop-sync merge conflict (`d47c626ac6`), reachability baseline
  re-derived via full `capture-baseline-provenance.py --mode capture`
  (modules 1629→1630, `4a3a72bf2b`), all gates + suites green on the merged
  tree; diff-coverage producers = backend + fleet_comms suites (test files
  exempt by declaration).
