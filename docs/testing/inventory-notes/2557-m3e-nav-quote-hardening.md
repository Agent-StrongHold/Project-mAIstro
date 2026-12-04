---
inventory-delta:
  tests/: +3
---

# #2557 nav-claim quoting hardening

Scope frozen: issue #2557 only; the lane-owned exit gate
`scripts/check-m3e-conformance-exit.py`, its adjacent tests, and inventory
notes. No sibling implementations, ledger/grant edits, or GitHub mutations.
Starting head: `d3d70580ef2784fe498de68225a723a5e27d328d`; worktree clean, all
prior commits preserved.

## Driver checks and defect found

The job directory contains **no `check-*.log` files**; driver deterministic
checks are unavailable for this dispatch, so all validation below was executed
locally against head `d3d70580e`.

Re-validation of the delivered instrument: 52 gate tests pass; the committed
honest-incomplete ledger exits 0; a fabricated `exit_ready=true` closure over
the real tree exits 1 with 7 findings. AC-1..AC-4 re-confirmed unmet against
the reachable tree (legacy rail, no owner HTML, 9 legacy e2e specs, zero
composition-runtime matches); ruff check/format clean.

A focused fail-open probe of the lane-owned checker then found a real bypass
of the AC-1 nav re-derivation: `_NAV_DESTINATION` matched only
double-quoted destinations. A legacy destination written as `'/dags'` or
`` `/dags` `` — both valid TSX — was invisible to the re-derivation, and
`_nav_findings` returned **no findings** for a rail still carrying it
(reproduced live at the starting head). Same defect class as the previous
round's malformed-claim repair: a shape the checker mis-parses defeats a
closure rejection the issue states verbatim.

## Repair

- `_NAV_DESTINATION` now matches `"/x"`, `'/x'` and `` `/x` `` via a
  quote-character capture with backreference; `destinations` extraction uses
  `finditer` group 2.
- 3 regression cases: single-quoted legacy destination rejected;
  template-literal legacy destination rejected; canonical `/home` and
  `/projects` in alternate quoting still accepted (so the widening cannot
  break a legitimate rail).

## Validation executed

- `uv run pytest tests/test_check_m3e_conformance_exit.py -q`: **55 passed**.
- Regression control: the bypass probe above (`_nav_findings` clean on a
  single-quoted `/dags` rail) fails against the pre-repair matcher by
  construction — the new cases assert the exact finding the old regex could
  not produce.
- `uv run ruff check .`: **passed**; `uv run ruff format --check .`:
  **already formatted**.
- `uv run python scripts/check-suite-inventory.py --suite tests/`: **passed**
  (collected count = prior 7179 + 3).
- Live gate: honest ledger **exit 0**; fabricated closure over the real tree
  **exit 1**.

## Acceptance disposition (unchanged by this repair)

AC-5 forbiddance instrument remains delivered and now cannot be gamed by
destination quoting. AC-1..AC-4 and the DoD remain UNMET and owned by the open
sibling chain (#2551, #2552–#2556, #1048, #2549, #2274; owner HTML on unmerged
DRAFT PR #2558). Issue-wide completion remains blocked on those dependencies;
this round only hardens the exit evidence gate.
