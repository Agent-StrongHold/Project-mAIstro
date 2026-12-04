---
inventory-delta:
  tests/: +29
---

# M3-E exit-gate rejection-branch coverage (CI-repair round)

## What the delta records

The merge-queue Coverage gate (publish-set floor + diff coverage) failed at
head `e41e74ac526e` on exactly one file:
`scripts/check-m3e-conformance-exit.py` at **87.1% of 271 changed lines**
(floor 90%) — the CI log named 35 uncovered lines
(166, 167, 169, 171, 217, 302, 306, 312, 331, 343, 352, 355, 372, 377, 378,
381, 395, 400, 401, 404, 406, 414, 437, 454, 457, 461, 464, 478, 508, 509,
510, 516, 517, 522, 540). Every one of those lines is a rejection/error
branch of the gate: an unreadable or non-object ledger, a wrong
`schema_version`, an evidence path absent from the tree, a missing or
unparseable `AppShell.tsx`, a non-map `approved_utilities`, a canonical
destination approved as a utility, a missing owner HTML/fixture/screenshot
matrix, a missing journeys or scenarios map, a journey/scenario entry absent,
a spec without the `.spec.ts` suffix, a conformance test outside the suite,
missing negative controls, a wrong-shape linked commit, a missing inventory
document / linked commits / ac links / preserved gates, an `exit_ready=true`
ledger with no `claims` object, and the `main()` paths (GateError print,
non-list `waiting_on`, per-entry waiting print) plus the
`if __name__ == "__main__"` tail.

This note closes that gap: 29 tests added to
`tests/test_check_m3e_conformance_exit.py` (69 -> 98 collected), each
asserting the specific finding text its branch emits, so a validator that
silently skips a malformed shape fails by name. The `__main__` tail is
covered by executing the script via `runpy.run_path(..., run_name="__main__")`
against an honest ledger and observing `SystemExit(0)`. No tests were removed
or renamed; no production code changed.

## Validation executed

- Reproduced CI's exact failure first (before the fix), with the
  `coverage-scripts` producer's own measurement shape:
  `coverage run --branch --source=scripts -m pytest
  tests/test_check_m3e_conformance_exit.py tests/test_check_ratchet_provenance.py`
  then `coverage xml` then
  `python scripts/check-diff-coverage.py coverage.xml --base d1364b9b` ->
  same file, same 87.1%, same uncovered line list as the CI log.
- After the fix the same command chain prints:
  `ok: every measured file this change touches is at or above 90% lines / 80%
  branch arcs`.
- `uv run pytest tests/test_check_m3e_conformance_exit.py -q`: 98 passed.
