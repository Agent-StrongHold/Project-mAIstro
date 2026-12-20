---
inventory-delta:
  packages/maistro-rsi/tests: +22
---
# 2968-m8a-leaf-evidence-ledger

Twenty-two test cases added to `packages/maistro-rsi/tests/test_m8a_leaf_evidence_ledger.py`
when the 16-leaf M8-A evidence ledger (#2968, slice `m8a-leaf-evidence-ledger` of epic
#880) was consolidated into `docs/research/880-advanced-verification-assurance.md`. The
module is the slice's "path scan, not eyeballed": it reads repository markdown only,
imports nothing from `maistro`, and fails when a leaf row is missing or duplicated, when a
ledger disposition differs from the single terminal disposition the cited source line
states, when a cited `path` / `path:line` does not resolve, when the research index stops
linking a leaf's record or an index row contradicts the ledger, or when the epic note's
acceptance table again marks the leaf-disposition row UNVERIFIED. No existing test moved
and no test was removed; the delta is this one new file.

- Six gate tests: one row per leaf (16 leaves + follow-up #918) in both ledger tables, in
  order; every disposition is the one its source record asserts on the cited line *and*
  the record's first asserted disposition in its disposition section (so a "move to
  GRADUATE when …" condition cannot be mistaken for the held disposition); the tally is
  2 GRADUATE / 11 INCUBATE / 0 REJECT / 3 WATCH over the 16 leaves; every backtick path
  citation in the section resolves (bare file names must resolve to exactly one file —
  the scan rejected a bare `test_conformance_teeth.py` that exists in two suites, which is
  why the ledger cites its full path); the research index links every leaf's record and
  its rows agree with the ledger; the acceptance table carries no UNVERIFIED
  leaf-disposition row.
- Two parametrized pointer-record tests (#883, #892): each pointer note links its
  authoritative `docs/testing/` record and quotes the same disposition line the ledger
  cites.
- Ten negative controls, each mutating the real ledger or index text in memory and
  requiring the specific rejection: a dropped evidence row, a dropped experiment-record
  row, a duplicated row, a flipped disposition, a missing path, an out-of-range line, a
  source line outside the disposition section, a two-token disposition cell, a leaf
  dropped from the index, and a relapsed UNVERIFIED acceptance row. Two more tests pin
  the parsers' shapes (bold/heading assertions ignore plain "move to" prose; the citation
  classifier ignores dotted module paths and symbols), and one confirms a leaf reachable
  only through its `docs/testing/` record is still accepted as indexed.

The gate found real defects while being written — three wrong disposition-line citations
(#885, #886, #889 pointed at "move to" bullets rather than the held disposition) and one
leaf (#886) that the research index did not link at all — all corrected in the same
change, which is the evidence the negative controls are not the only thing it catches.
