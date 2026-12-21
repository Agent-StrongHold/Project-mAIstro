---
inventory-delta:
  tests/: +9
---
# 2832 CI repair — package-boundary gate CLI surface coverage & quality-split contract

Repair round for #2832's merge-queue evaluation. Two root-suite additions:

1. **+2 in `tests/test_ci_quality_split.py`** (from commit `b74ddffb47`): adding
   `quality-package-boundaries` to `tests/fixtures/ci_quality_obligations.json`
   expanded the parametrized quality-split contract tests by two node IDs.
2. **+6 in `tests/test_check_package_boundaries.py`**: the diff-coverage gate
   (per-file 90% lines / 80% branches) measured `scripts/check-package-boundaries.py`
   at 78.6% of changed lines because `main()` was only ever executed through
   `subprocess.run` in the existing tests, which coverage cannot see, and the two
   defensive paths (`_module_reaches`' SyntaxError skip, `_relative`'s
   out-of-root fallback) had no test at all.

3. **+1 in `tests/test_check_package_boundaries.py`** (develop-sync round,
   merge of `69a7e60ba3`): the bank re-captured at landing — develop's #2842
   (`21a8223a9c`) added one annotation-only `maistro.tasks.lanes` import in
   `maistro_rsi/pack_proposal.py`, and develop removed every RSI-into-install
   internal import (12 stale rows pruned). `test_lanes_bank_is_exactly_the_one_type_import_develop_landed`
   pins the lanes share of the bank to exactly that row and install to none,
   so a second lanes reach is a violation and never a quiet bank edit.

The +6 in `tests/test_check_package_boundaries.py` are meaningful, not
coverage-chasing: each pins an exit/output contract of the gate CLI —

- `test_unparsable_module_is_skipped_not_a_crash` — a syntactically invalid
  file is skipped by the scan instead of crashing the gate (the named
  degenerate path, not the happy one).
- `test_relative_falls_back_outside_the_root` — `_relative` returns an
  unrelated absolute path unchanged instead of raising, so a future caller
  cannot silently grow a dependence on the exception.
- `test_main_reports_the_banked_real_tree_ok` — `main()` on the real packages
  tree exits 0 and prints the bank-size ok line (the green CI shape).
- `test_main_custom_root_judges_edge_by_edge_and_passes` — a synthetic scan
  root is judged without the repo bank and prints the scanned-edge ok line.
- `test_main_exits_1_and_names_the_violation` — the deliberate-violation
  contract through `main()`'s own exit code and stderr wording.
- `test_main_reports_stale_bank_rows` — a bank row the real scan no longer
  finds fails `main()` naming the row (shrink-only bank, via a
  `BANKED` monkeypatch on an otherwise-clean real tree).

Fails on regression: a `main()` that stops refusing violations, tolerates
stale bank rows, mis-reports the ok line, crashes on unparsable files, or
lets a future `_relative` caller depend on an exception.
