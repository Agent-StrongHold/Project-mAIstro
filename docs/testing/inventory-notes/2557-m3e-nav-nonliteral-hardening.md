---
inventory-delta:
  tests/: +4
---

# #2557 nav-claim non-literal-destination hardening

Scope frozen: issue #2557 only; the lane-owned exit gate
`scripts/check-m3e-conformance-exit.py`, its adjacent tests, and inventory
notes. No sibling implementations, ledger/grant edits, or GitHub mutations.
Starting head: `b5b4c320857e2aa89637f06ae86784656538f48a`; worktree clean, all
prior commits preserved.

## Driver checks and defect found

The job directory contains **no `check-*.log` files**; driver deterministic
checks are unavailable for this dispatch, so all validation was executed
locally against head `b5b4c3208`. The prior BLOCKED round (job
`1ec5e3a81d7b470cadb3bf41ded6001c`) died on a provider 429 before any work —
nothing to salvage beyond the four existing commits.

Re-validation of the delivered instrument at the starting head: 55 gate tests
pass; ruff check/format clean; suite inventory matches at 7182; the
workspace-retirement ratchet holds (89 entries, 78 -> 78); the committed
honest-incomplete ledger exits 0 mapping each unmet criterion to its owning
sibling issue.

A focused fail-open probe of the lane-owned checker then reproduced three
further evasions of the AC-1 nav re-derivation — the same defect class as the
two previous repairs (`d3d70580e` malformed claims, `b5b4c3208` quoting
styles), all reproduced live at the starting head with **no findings** for a
rail that cannot be re-derived:

- `to: LEGACY_DAGS` — a destination built from a variable contains no quoted
  literal, so the destination matcher never sees it;
- `to: ("/dags")` — a parenthesised destination sits outside the
  `\{to:\s*(["'`])` anchor;
- `...legacyRailEntries` — entries spread into `fullNav` from elsewhere carry
  no `to:` text at all.

Each lets a closure claim pass the nav gate over a rail that still
introduces a legacy subsystem page.

## Repair

- `_nav_findings` strips comments before extraction (comment text with
  quotes/backticks can no longer perturb parsing) and calls a new
  `_nav_structure_findings` that fails closed whenever the rail cannot be
  fully re-derived: after string-literal stripping, the count of code-level
  `to:` keys must equal the count of static string-literal destinations, and
  after collapsing object literals no residue may remain. A non-literal
  destination or a spread-in entry now yields a "cannot be re-derived"
  finding instead of being silently skipped.
- Re-derived behaviour on the real `AppShell.tsx` is unchanged: the same 19
  findings as the previous verify round (18 legacy destinations + no
  Projects entry), with zero structural noise.
- 4 regression tests: the three evasion shapes each rejected with a
  "cannot be re-derived" finding (proven to pass silently against the
  pre-repair script), and a comment-bearing realistic rail still fully
  re-derived with no structural false positives.

## Validation

- `uv run pytest tests/test_check_m3e_conformance_exit.py -q` — 59 passed
  (55 + 4).
- `uv run ruff check .` / `uv run ruff format --check .` — clean.
- `uv run python scripts/check-suite-inventory.py --suite tests/` — 7186 =
  7182 recorded + 3 + 30 outstanding deltas + 4 (this note).
- `uv run python scripts/check-workspace-retirement.py` — OK, 89 entries,
  78 -> 78.
- Live gate: honest ledger exit 0; fabricated `exit_ready=true` closure over
  the real tree exits 1.

Issue acceptance remains unmet by design: AC-1..AC-4 and the CI/UAT DoD wait
on the sibling chain (#2551-#2556, #1048, #2549, #2274; owner HTML on DRAFT
PR #2558). The gate keeps `exit_ready=false` honest; the issue stays open
until real exit proof, exactly as the issue's DoD requires.
