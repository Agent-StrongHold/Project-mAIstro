# Attempt retrospective — lane auto-2961 (issue #2961, slice eval-consumer-map-closeout)

## What I tried
- Job dir had no `check-*.log` files; recorded instead of guessing findings. Parsed `dispatch-context.json`; recovered slice prose from the retired ledger `docs/planning/epic-789-slices.md` @ e624837169 (file was removed by 72cb96dd27 after slices were filed on GitHub).
- Verified every slice AC against reachable behavior: read CONVERGENCE-MATRIX.md §"One scoring loop" (186-201), ADR-092926-7a01 §9, ADR-093026-7a90 decision 6, SPEC-093026-7a90 AC-9, test docstrings.
- Ran `test_m7_a7_eval_consumer_map.py` (7 passed) and `test_non_production_reachability.py` (13 passed); fitness dir 100 passed + 1 environmental failure; design bank-row suites 191 passed.
- Proved both guards fail on the REAL tree: temporarily added `import maistro_evolve` and a `design_quality_score` field to `maistro_design/engine.py` (backup/restore via shutil, no git destructive ops) — each guard failed with the exact offender line; tree restored byte-identical.
- Repaired stale evidence bookkeeping: flipped SPEC-093026-7a90 AC-9 and SPEC-092926-7a02 AC-4 markers `unproven`→`proven` with test citations; added `@pytest.mark.ac` to the two guard tests; corrected the 7a90 `decision-unproven` body (AC-1..AC-8 and AC-10).
- Ran: ruff check/format (clean), check-suite-inventory (21 suites match), check-doc-links (0 broken), check-adr-index (OK), maistro-registry validate (2 specs clean), check-ac-state default + deterministic mandate proof.

## What worked
- All slice deliverables already exist at develop head (landed by merged M7-A7 work, e.g. 22f5dc4e26); this lane validated them and repaired only the stale spec markers.
- Counter-level proof the flips are safe: criteria 1154→1154, orphans 2→2 (my markers name real criteria), ticked-but-unproven 46→46, markers 809→811 (report-only); `touched_since` = EMPTY so the CI `--mandate` path has nothing to demand; `quality/ac-state.json` is untracked and regenerated.
- Deterministic mandate proof via `snapshot_at(HEAD)` vs working-tree corpus (no hour-long test battery needed locally).

## What didn't
- First `uv run` created a base-deps-only venv → `check-suite-inventory.py` failed collecting extensions/`maistro-ext-harness`; fixed by `uv sync --locked --extra dev` (exit 0, 21 suites match).
- My `check-ac-state.py --compact` invocation deleted 62 unrelated branch notes and rewrote `_baseline.json` — unintended; restored every file byte-identical from HEAD via `git show` before committing anything (no git destructive commands used).
- `test_compatibility_windows.py::test_compatibility_registry_uses_trusted_base_and_durable_evidence` fails here by design: "the base revision resolves to HEAD itself (a2d6ae9cb11a)..." — environmental for base==head lanes, not a code defect.
- `check-ac-state.py --run-tests --mandate` runs the full multi-root battery (~hours); not run locally — CI re-measures; the mandate touched-set is provably empty.

## What might work next
- Supervisor may close #796/#2961 bookkeeping once this lands; #21/#552 stay owners of promotion/RSI.
- If a future lane flips more 7a90 loop-runtime ACs (AC-1..AC-8, AC-10), annotate their modules in the spec front matter (`ac-modules:`) so the `reachable` rung is measurable.
- For faster local lane validation, seed `uv sync --locked --extra dev` into lane bootstrap so inventory gates don't false-fail on the base venv.
