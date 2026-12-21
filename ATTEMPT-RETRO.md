# Attempt retrospective — lane L2966 (issue #2966, slice m8-emerging-directions-disposition)

## What I tried
- Parsed `dispatch-context.json` (job 65eed714...): issue body, parent epic #878, prior retro. Prior attempt (ba7beb7e...) died on a provider 429 before any work — started fresh.
- Recovered the retired slice ledger (`docs/planning/epic-878-slices.json`, removed in 72cb96dd27/#3092) from git history to fix the slice's scope prose.
- Assessed all seven family notes (906–912): 906/907/912 already carried per-direction terminal dispositions; 908/909/911 had only epic-level WATCH; 910 had leaves "to be opened".
- Added per-direction disposition tables to 908 (A–H), 909 (A–I), 911 (A–H), per-leaf table to 910 (7 leaves) — each WATCH with reason + next required evidence, grounded in the note's own recorded seams/probes; rewrote each epic-level Disposition paragraph to reference the table.
- Updated `docs/research/README.md` index labels (908/909 → `WATCH (per direction)`, 910 → `WATCH (per leaf)`, 911 → `WATCH (per family)`).
- Added `tests/test_m8_emerging_direction_dispositions.py` (15 cases: per-note candidate/disposition cross-checks, README index-label pins, README summary-count check) + inventory note `docs/testing/inventory-notes/2966-m8-emerging-directions-dispositions.md` (+15, recorded via `check-suite-inventory.py --update`).

## What worked
- All validation green: `pytest tests/test_m8_emerging_direction_dispositions.py` 15/15; `check-suite-inventory.py --suite tests/` ok (7632); `check-doc-links.py` 0 broken; `ruff check .` / `ruff format --check .` clean; `tests/test_branch_policy.py` 12/12.
- Regression value proven: the new test run against HEAD's docs fails 8/15 (the four undispositioned notes + stale index labels); a 910 row-deletion mutation is caught loudly.

## What didn't
- No `check-*.log` files exist in the job directory (prompt's verifier claim unverifiable; recorded, not guessed).
- First 910 disposition table had a 3-column separator under a 2-column header — caught by self-audit and fixed before commit.

## What might work next
- Slice 6 (`m8-milestone-reconciliation-closeout`) can now consume per-direction dispositions for M8-G..M8-M directly from the notes' tables.
- Supervisor may open GitHub leaf issues for 910's seven leaves; the note's Record section says opening leaves remains future work, so no doc change needed first.
- #905 (M8-F, still `WATCH (epic)`) belongs to slice 3 (`m8-routing-inference-closeout`), deliberately untouched here.
