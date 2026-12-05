---
inventory-delta:
  tests/: +20
---

# #2672 — the maistro-server naming gate

`tests/test_check_naming_server.py` is new: 20 node IDs holding the tree to
the maistro-engine → maistro-server rename. The gate <!-- legacy-name: maistro-engine -->
(`scripts/check-naming-server.py`, wired as a step in ci.yml's
`lint-and-type-check` job) scans every tracked file for the old token —
`maistro-engine` — in any written form  <!-- legacy-name: maistro-engine --> — hyphen, underscore, dot, space, glued, any case — in content
and in file names, and fails on any occurrence whose line does not carry the
`legacy-name:` marker. The marker is what lets MIGRATION.md name the old name
and get.sh resolve a pre-rename install in place while still making
reintroduction impossible: a marker admits exactly its own line, and the test
pins that a marker on a neighboring line launders nothing.

Four tests exercise the whole-tree `check()` against synthetic git
repositories (unmarked hit located by file:line, marked line admitted, a file
NAMED after the old name failing even when empty, and the excluded historical
records — repair notes, the provenance-pinned benchmark corpus — skipped by
their stated reasons). The twentieth runs the gate as a subprocess against
this checkout and asserts the tree is actually clean, which is the AC-4
end-to-end proof rather than a fixture-shaped tautology.

Seven scan tests cover the separator/case matrix and the two near-miss
boundaries: the bare word `engine` (design engine, search engine) is not
governed, and the new `maistro-server` name is not a hit. No existing test
was removed or renamed; the other suites are unchanged.
