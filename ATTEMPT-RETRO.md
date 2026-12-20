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
# ATTEMPT RETRO — issue #2861 (Workshop core protocols), lane L2861

## What I tried
- Resolved the preserved develop sync conflict (`ATTEMPT-RETRO.md`), committed merge of `f5bf1e6b1d`, fetched and merged `origin/develop` (`48254f8d24`), and verified `quality/*.json` against `origin/develop`.
- Reproduced all 10 failed PR #2874 CI checks locally and fixed every root cause without weakening gates or amending ratchet ledgers:
  - Enumeration coverage + `exact-debt-ledger`: added `maistro.workshop` to `CORE_PUBLIC_SURFACE` in `scripts/verify-wheel-imports.py`.
  - Contract markers + `exact-debt-ledger`: added module/function `@pytest.mark.contract("boundary"|"behavioral")` markers on tests cited by `ADR-121326-2861`.
  - Radon + Xenon: refactored `manifest.py` (`_parse_ui`, `_parse_ui_contribution`) and `runtime.py` (`compose_adaptive`) below CC 10; also aligned manifest `ui` widget/view id max length to 64 chars (Codex P2 #7).
  - Pyright: added `parse_host_surface()` in `workshop/model.py` and used it in `registry.py`, `sqlite_store.py`, and `pg_store.py` (0 pyright errors in all touched files).
  - Formal conformance (`check-m1-convergence-freeze.py`): documented `M1 product-local projection: Workspace` (and `Template` on `*TemplateStore`) on the 8 workshop store/protocol classes.
  - Acceptance state (`check-ac-state.py`): added `**AC-1**..**AC-4**` and `ac-modules:` to `ADR-121326-2861`, marked tests with `@pytest.mark.ac(...)`, and made `tests/conformance/_legs.py` honor `MAISTRO_TEST_PG_DSN` alongside `MAISTRO_TEST_DATABASE_URL` so PG legs run in `quality-acceptance`.
  - Coverage gate: added `test_workshop_conformance.py` to `coverage-postgres` in `.github/workflows/quality.yml` (+ updated `tests/fixtures/ci_quality_obligations.json`), added boundary-model and >64-char id tests (+2), and recorded `docs/testing/inventory-notes/2861-ci-gate-repair-and-model-bounds.md`.

## What worked
- `check-ratchet-provenance.py` (all 9 delegated ratchets), `check-shipped-surface-truth.py --require-clean`, and `check-vulture-baseline.py` (CI argv: 1196 -> 1195, 0 unclassified) all exited 0.
- `check-radon-baseline.py` (124 -> 124, 0 new), `xenon` (0 workshop/manifest findings, 0 module/avg violations), `check_enumerations.py`, `check-contract-markers.py`, `check-m1-convergence-freeze.py --base origin/develop`, `check-formal-oracle-independence.py`, `check-durable-table-inventory.py` (139 tables), `check-doc-links.py`, and `maistro-registry validate --strict` all exited 0.
- `ruff check .`, `ruff format --check .`, `mypy --strict` (12 touched files, 0 errors), and `pyright` (0 errors on all touched files) all passed.
- Real PostgreSQL 18 runs: 168/168 passed (`MAISTRO_REQUIRE_PG_LEGS=1`) with `check-diff-coverage.py --base origin/develop` passing all 13 measured files (>= 90% lines / >= 80% branches); `ac_outcome_plugin` with `MAISTRO_TEST_PG_DSN` only passed 111/111 (`ADR-121326-2861/AC-1..AC-4` all `reachable`, `run_mandate` rc=0).
- `check-suite-inventory.py` matched `maistro-core` (21080), `hive-conductor` (5550), and `tests/` (7379); 248 passed across hive module registry, CI split, coverage topology, and durable-table tests.

## What didn't
- Full-repo `pyright` reported 24 vs baseline 23 locally because this worktree venv (`--extra dev`) omits `maistro_bootstrap` (`cli/_install.py:19`, untouched; CI installs `--all-extras`); 0 errors in any touched file.
- Hosted `DevSkim: queued` and full multi-producer CI coverage merge could not be executed locally.

## What might work next
- Re-run hosted CI on PR #2874 at this head to verify all 10 previously failed checks plus `DevSkim` turn green.
- Follow-up #2862 (shell/host split): wire `services.home_layouts` onto `WorkspaceLayoutStore` so the protocol gains a hive production consumer.

---

# Attempt retrospective — lane L2966 (issue #2966, slice m8-emerging-directions-disposition)

## What I tried
- Parsed `dispatch-context.json` (job 65eed714...): issue body, parent epic #878, prior retro. Prior attempt (ba7beb7e...) died on a provider 429 before any work — started fresh.
- Recovered the retired slice ledger (`docs/planning/epic-878-slices.json`, removed in 72cb96dd27/#3092) from git history to fix the slice's scope prose.
- Assessed all seven family notes (906–912): 906/907/912 already carried per-direction terminal dispositions; 908/909/911 had only epic-level WATCH; 910 had leaves "to be opened".
- Added per-direction disposition tables to 908 (A–H), 909 (A–I), 911 (A–H), per-leaf table to 910 (7 leaves) — each WATCH with reason + next required evidence, grounded in the note's own recorded seams/probes; rewrote each epic-level Disposition paragraph to reference the table.
- Updated `docs/research/README.md` index labels (908/909 → `WATCH (per direction)`, 910 → `WATCH (per leaf)`, 911 → `WATCH (per family)`).
- Added `tests/test_m8_emerging_direction_dispositions.py` (15 cases: per-note candidate/disposition cross-checks, README index-label pins, README summary-count check) + inventory note `docs/testing/inventory-notes/2966-m8-emerging-directions-dispositions.md` (+15, recorded via `check-suite-inventory.py --update`).

## What worked
- All validation green: `pytest tests/test_m8_emerging_direction_dispositions.py` 15/15; `check-suite-inventory.py --suite tests/` ok (7632); `check-doc-links.py` 0 broken; `ruff check .` / `ruff format --check .` clean; `tests/test_branch_policy.py` 12/12.
- Regression value proven: the new test run against HEAD's docs fails 8/15 (the four undispositioned notes + stale index labels); a 910 row-deletion mutation is caught loudly.

## What didn't
- No `check-*.log` files exist in the job directory (prompt's verifier claim unverifiable; recorded, not guessed).
- First 910 disposition table had a 3-column separator under a 2-column header — caught by self-audit and fixed before commit.

## What might work next
- Slice 6 (`m8-milestone-reconciliation-closeout`) can now consume per-direction dispositions for M8-G..M8-M directly from the notes' tables.
- Supervisor may open GitHub leaf issues for 910's seven leaves; the note's Record section says opening leaves remains future work, so no doc change needed first.
- #905 (M8-F, still `WATCH (epic)`) belongs to slice 3 (`m8-routing-inference-closeout`), deliberately untouched here.
