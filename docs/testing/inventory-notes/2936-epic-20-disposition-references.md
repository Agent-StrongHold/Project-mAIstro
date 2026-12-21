---
inventory-delta:
  tests/: +13
---
# 2936-epic-20-disposition-references

Thirteen node IDs under `tests/` when epic #20 (M3-B) gained its explicit deferral log and
final disposition (`docs/planning/epic-20-m3-b-disposition.md`, Slice 5 / #2936). Nothing was
removed or moved between suites.

- `test_epic_20_disposition_references.py` (twelve node IDs, three classes). The deferral log
  is only "explicit" if its references resolve, so the module checks the document against the
  tree it lives in rather than against GitHub (which it records as a dated capture):
  - every `#N` / `PR #N` cited before the reference table has a verified-reference row, and
    every row carries an OPEN / CLOSED / MERGED state;
  - every backticked path and every ADR / SPEC id cited resolves to a file;
  - every `D<n>` deferral row has a gap, an owner that names a verified issue, a target, and
    evidence that cites a path or an issue; rows owned by an *open* issue target that issue's
    milestone rather than "post-v1.1" (tracked work is not a deferral); rows number D1..Dn;
  - the §1 disposition follows from the child states it records: any OPEN child forces "stays
    open", all-closed forbids it, §1 states agree with §5, and #93/#94/#95/#773 are OPEN with
    slice #2933 as their re-proof;
  - the `KNOWN-GAPS.md` repairs this slice made still read true (six sections plus the
    release-notes block), the checker flags the pre-repair wording — including when it is
    re-wrapped across lines — and the stale `(#346)`/`(#347)` owner cites are gone from
    `SECURITY.md` (all four, including the skill-tier row repaired once its claims were
    verified) and from `README.md`'s Scan row, which must keep its D21 residual link
    instead of a false issue token;

  Shown failing against the regressions it names: run against the pre-repair `KNOWN-GAPS.md`
  it reports 14 defects; against a copy of the document with one reference row dropped and
  one cited path misspelled it fails `test_every_cited_issue_and_pr_has_a_verified_reference_row`
  and `test_every_cited_path_exists_on_the_tree`; the README check fails on the stale
  `security_scan` (#346) wording it replaced.
