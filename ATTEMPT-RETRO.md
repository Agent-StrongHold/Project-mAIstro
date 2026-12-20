# Attempt retrospective — lane L2965 (slice m8-cognition-families-closeout)

## What I tried
- Parsed `dispatch-context.json` (17 sources): issue #2965 body/labels/comments, epic #878, retired slice ledger recovered from git (`git show ee88989aac:docs/planning/epic-878-slices.md` — Slice 4 = M8-C #920–#924, M8-D #925–#929, M8-E #930–#933 to terminal dispositions).
- Audited all 14 in-scope notes + README index at head `a2d6ae9cb1`: leaves #920–#931 all carry dispositions with artifacts; found 4 real gaps — README index orphans (903 epic note, 925 leaf note), #903 epic's per-leaf block stale (D1/D4/D5 WATCH vs leaf INCUBATE), #933's WATCH row without an explicit trigger.
- Wrote `packages/maistro-rsi/tests/test_m8cde_closeout_contract.py` (+89 nodes): pins dispositions, WATCH triggers, INCUBATE next-evidence, artifact existence, index coverage, epic↔leaf agreement.
- Fail-first: 7 failed / 79 passed / 3 skipped pre-repair (exactly the named gaps); repaired docs; then 86 passed / 3 skipped.
- Repairs: `docs/research/README.md` (903+925 rows, INCUBATE count 7→8), `903-...md` (D1/D4/D5 → INCUBATE with leaf-note pointers), `904-...md` (#933 trigger phrased explicitly, semantics unchanged).
- Inventory note `docs/testing/inventory-notes/2965-m8-cde-closeout-contract.md` (+89 rsi).

## What worked
- Fail-first cycle proved the test catches the regressions it names (not fixture-pinned).
- All 12 M8-C/D/E harness suites pass live: M8-C 214, M8-D 174, M8-E 160; 186 authority/no-maistro-import contract tests pass; `scripts/bench_graph_pattern_reuse.py` reproduces #929's INCUBATE (scaled run).
- Gates: `ruff check .` clean, `ruff format --check .` 5070 files clean, `check-doc-links.py` 903 files 0 broken, `check-suite-inventory.py --suite packages/maistro-rsi/tests` ok (2056 collected), `check-retired-guidance.py` ok.

## What didn't
- Two of my first-pass checkers needed fixing: WATCH test used `pytest.fail` for INCUBATE leaves (→ skip), and epic-row matching took only the first physical line of wrapped rows (→ paragraph join).
- The prompt's "check-*.log files" do not exist in the job dir (only dispatch/manifest/events); deterministic verification evidence here is the fail-first pytest cycle above.

## What might work next
- Verifier can re-run: `uv run pytest packages/maistro-rsi/tests/test_m8cde_closeout_contract.py -q` (86 passed, 3 skipped) plus `python3 scripts/check-suite-inventory.py --suite packages/maistro-rsi/tests`.
- Slice 2 owner (M8-A) still has index orphans `880-advanced-verification-assurance.md` and `886-workspace-noninterference.md` — out of this slice's families, untouched.
- If epic #903's note is later reflowed, the contract test enforces leaf-note ownership; keep "token-first" row shape (`**D1 (#925) — INCUBATE.**`).
