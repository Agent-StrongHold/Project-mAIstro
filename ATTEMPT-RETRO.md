# ATTEMPT-RETRO — #2876 (L2876) round 8: develop sync `b186f8b8` completed (merge `0241bcbe0b`), the named coverage gate's diff-coverage half reproduced locally — real content gap found, fixed with 7 stub pins

## What I tried
- Snapshot: two items, in order — (1) resolve the preserved develop-sync
  conflict, (2) re-prove #2876 acceptance at the merged head, fixing the named
  CI gate failure if it had a content component. Item 1: the worktree held an
  in-progress merge of `origin/develop` `b186f8b8` (#2885 stacked-run
  decisions) with exactly one conflicted file (`ATTEMPT-RETRO.md`; the staged
  files were develop's own auto-merged content). Resolved per house pattern
  (#2876 round-7 primary, L2885 retro as appendix), committed the merge
  `0241bcbe0b`; `git merge-base --is-ancestor origin/develop HEAD` true;
  `git diff --numstat origin/develop HEAD -- quality/` empty (ledgers
  byte-identical to develop, 0 rows lost); ruff check/format green (8040 files).
- Item 2: reproduced the named `Coverage gate (publish-set floor + diff
  coverage)`'s diff-coverage half locally with the `coverage-unit` producer's
  exact argv (`coverage run --branch --source=packages/maistro-core/src/maistro
  -m pytest packages/maistro-core/tests --timeout=30 -q`, REQUIRE_AUTH=false,
  MAISTRO_DRY_RUN=1, no PG DSN — the unit job's own env) and
  `scripts/check-diff-coverage.py coverage.xml --base b186f8b8`. **It failed on
  this branch's own lines**: `memory/store.py` 77.8% of 18 changed branch arcs
  (need 80%; partial at 146/160/175/201 — the retirement fallback's
  degenerate-record sides) and `tasks/queue.py` 89.5% of 19 changed lines (need
  90%; the unwind helper's close-already-done re-raise at 240 and
  abnormal-exit finally at 245).
- Fixed the real gap with 7 stub pins, never a gate change: 5 in
  `test_engine_loop_retirement.py` (retirement skips a record without a usable
  `terminate`; tolerates a connection without a transport; tolerates a
  transport without a socket; factory stable within one loop; factory None
  without an engine) + 2 in `test_receipt_write_unwind.py` (a close task
  killed mid-close by a later sweep must re-raise, not hang; an abnormal exit
  cancels the in-flight close — the abandoned-coroutine shape whose collection
  spawns the `Connection._cancel` warning). Inventory note delta +10 → +17
  (`docs/testing/inventory-notes/2876-asyncpg-cancel-loop-aware-engine-cache.md`).
- Re-proved everything at the final tree: full core leg under the producer's
  exact argv **19699 passed, 1437 skipped, 9 xfailed** (11:57) → diff-coverage
  gate **exit 0** ("every measured file ≥ 90% lines / 80% branch arcs");
  battery neighborhood documented shape (`PYTHONASYNCIODEBUG=1` + origin depth
  25, scratch PG `maistro-2876-pg`): **2025 passed, 10 skipped, 0 "never
  awaited", 0 unclosed, 0 unraisables** (×2 runs incl. pre-fix 2018 ×2, same
  0-0-0); structural tests with live PG **31 passed**; suite inventory 21
  suites ok (+7 recorded), vulture CI argv 1195→1195, stale-baselines 3 ok,
  provenance verify ×3, test-duplicates — all exit 0.

## What worked
- Reproducing the gate locally turned a "red on infra" claim into evidence:
  the hosted combine dies on the producer artifact-upload ENOTFOUND cascade
  *before* content is ever judged, so the diff-coverage half of the named
  failure had never actually run on this branch's files — and it had a real
  content component (77.8%/89.5%) invisible to six prior rounds' gate lists.
- The degenerate-record and kill/abnormal-exit pins are meaningful, not
  padding: a live asyncpg connection always has a terminate, a transport and a
  socket, so no real-connection suite could ever reach those arcs; each pin
  asserts structure (flags, task state, attributes), no GC or timing
  dependence.
- The merge + ledger checks held exactly as in rounds 5–7: only the retro
  conflicted; quality/ numstat vs origin/develop empty post-merge.

## What didn't
- Prior rounds' "all gates green at <head>" claims never included a
  diff-coverage run against the real base on this branch's own changed files —
  the named gate failure was attributed wholly to the artifact-upload cascade.
  The cascade is real (ENOTFOUND on `Failed to CreateArtifact`), but it masked
  a fixable content gap.
- The publish-set 87% floor leg was not reproduced locally (needs the
  Go-built MinIO server plus all five unit legs and the archive producer);
  recorded as residual — the floor is an aggregate over ~42k statements,
  content-insensitive to ~150 newly covered lines.
- The hosted artifact-upload failure itself remains infra: a hosted re-run is
  required, not a code change.

## What might work next
- Merge: the named gate's content half is now proven green under the
  producer's exact condition; request a hosted CI re-run for the artifact
  half (or wait for the upload service to recover) — nothing left in-repo.
- If a future producer adds suites that exercise degenerate connection
  records, the +7 pins stay the structural reference for the fallback's
  contract.
- Upstream follow-ups stand (cannot be filed from this lane): asyncpg
  out-of-band cancel connection vs loop-shutdown race (`connection.py:1682`)
  and the SQLAlchemy connect-dispatch cancellation leak (residual section of
  ISSUE-2876-NOTES.md).

---
Appendix — earlier retros on this file, full text in git history:
- **Round 7** (`7467d5406d`): develop sync `2d35c37280` completed
  (`491e523b7c`), fix re-validated at merged head; two-run battery isolated
  GC timing for 4 upstream-family unraisables (4 → 0), fixed family 0 in
  every run.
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
