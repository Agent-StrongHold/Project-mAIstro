# Attempt retrospective — lane L2968 (slice `m8a-leaf-evidence-ledger`, epic #880)

## What I tried
- Recovered the retired slice contract from git (`git show 72cb96dd27^:docs/planning/epic-880-slices.md`) — the issue body only says "use the retired file on develop"; slice 1 = ledger in the epic note + register #883/#892 in the research index + verified citations, no product/gate/`quality/*.json` changes.
- Read all 16 leaf records + #918 disposition sections verbatim (14 under `docs/research/`, #883 in `docs/testing/failpoint-matrix-evidence.md`, #892 in `docs/testing/conformance-suite-evidence.md`); tallied 2 GRADUATE / 11 INCUBATE / 3 WATCH / 0 REJECT.
- Edited `docs/research/880-advanced-verification-assurance.md`: new "16-leaf evidence ledger" section (two tables: experiment record; evidence + terminal disposition + source `path:line` + routed findings → owner), scope pointer, acceptance-table rows (leaf-disposition row no longer UNVERIFIED; metrics row points at the ledger with "not measured" discipline).
- Edited `docs/research/README.md`: table rows + prose-list links for #883 and #892 (pointer notes), added the missing #886 link, corrected the INCUBATE count to match the table (nine), added the 16-leaf accounting pointer.
- Added pointer-only notes `docs/research/883-deterministic-crash-failpoint-testing.md` and `docs/research/892-adapter-store-provider-conformance-suites.md` (link the authoritative `docs/testing/` records, quote the disposition line).
- Added `packages/maistro-rsi/tests/test_m8a_leaf_evidence_ledger.py` (22 tests: 6 gates, 2 pointer checks, 10 negative controls, 4 parser/classifier pins) + `docs/testing/inventory-notes/2968-m8a-leaf-evidence-ledger.md` (`packages/maistro-rsi/tests: +22`, written by `check-suite-inventory.py --update --note`).

## What worked
- The path scan found real defects in my own first draft: wrong disposition-line cites for #885 (:195→:189), #886 (:241→:236), #889 (:186→:184 — all "move to X" bullets), an ambiguous bare citation `test_conformance_teeth.py` (two files), and #886 absent from the index entirely. Each was fixed in the ledger/index, not the scanner.
- Gates (CI args): `uv run ruff check .` → "All checks passed!"; `uv run ruff format --check .` → 5072 files formatted; `uv run python scripts/check-doc-links.py` → 0 broken; `uv run python scripts/check-suite-inventory.py --suite packages/maistro-rsi/tests` → ok 1989; `check-test-duplicates.py` → ok; `check-retired-guidance.py` → ok.
- Tests: `pytest packages/maistro-rsi/tests/test_m8a_leaf_evidence_ledger.py -q` → 22 passed; full `pytest packages/maistro-rsi/tests -q -x` → 1985 passed, 4 skipped (pre-existing), 119 s.
- Inventory notes named by leaf records (`883-…`, `885-…`, `887-…`) were folded into `docs/testing/inventory/baseline.json`; citing the baseline instead kept every citation resolvable.

## What didn't
- `check-doc-links.py` first failed on my `[docs/testing/](../testing/README.md)` link — no such file; pointed the link at the directory.
- A validator bug: for a single-line citation the slice ran to end-of-file and swept #881's later "**WATCH (follow-up…)**" bullet ("#881: ledger says INCUBATE but … asserts ['INCUBATE', 'WATCH']"); fixed with `end = last or first`.
- One negative control initially did not raise ("DID NOT RAISE LedgerError"): dropping #883's pointer link leaves its `../testing/` record link, so the leaf stays indexed — retargeted the control at #884 and added a test documenting the accepted case.
- Pre-existing and left untouched (recorded in the ledger's "Recorded discrepancies"): the #918 note header reads "Leaf: #884"; leaf-internal anchors such as `manifest.py:147` have drifted.

## What might work next
- Slice 2 (`m8a-baseline-remeasurement`): re-measure the mutation PR gate / schemathesis legs and replace the "parked"/"absent" baseline rows in `test_m8a_assurance_baseline_research.py` (the epic note's historical audit is intentionally left as-is for that slice).
- Slice 3 (`m8a-assurance-matrix-synthesis`): the ledger's "Evidence and terminal disposition" table is the source for the 16 technique rows; `test_m8a_leaf_evidence_ledger.py::LEAVES` and `ledger_rows()` are reusable for the row count assertion (6 baseline + ≥16 technique).
- Slice 4 (`m8a-finding-owner-routing`): the "Routed findings → owning milestone" column enumerates the findings (#892 F2/F3/F5/F6, #890 ×2, #894, #896 ×2, #882, #888 ×3, #889); owners are recorded there, not yet filed.
- Optional doc hygiene for the owning notes: fix the #918 header leaf number and the drifted line anchors inside leaf records.
