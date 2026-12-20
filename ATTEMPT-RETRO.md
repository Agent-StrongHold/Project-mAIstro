# Attempt retrospective — epic #453 decomposition lane (auto-453-453-decomposition)

Attempt `ebddada6` (prior: `37bf6ad6` handoff-committed at 65d38a80; `3c5777e0` died on a
provider 403 before doing anything). Builds on that work; nothing was discarded.

## What I tried
- Resolved the preserved develop-sync conflict first: `git fetch origin develop` (unchanged at
  0857318), verified the in-progress merge was faithful (`git diff --cached --numstat
  origin/develop` = only our 3 surfaces; `quality/` identical to develop), kept our
  `ATTEMPT-RETRO.md` (develop had deleted the stale #2861 retro in 72cb96dd27/#3092), committed
  the merge as `3006dddce9`.
- Re-verified every factual claim in `docs/planning/epic-453-slices.md` against the 10:22Z
  dispatch snapshot (`dispatch-context.json`: issue body, 19 comments, 71 timeline events, 23
  sub_issues, 3 linked PRs' file lists) and against the merged tree — not the prior retro.
- Found and fixed a material error: PR #2230 was **closed unmerged** (`merged_at=None`, closed
  2026-12-15 "superseded by PR #2504 / #2508"; neither on develop) — the doc claimed it
  "landed on newer develop".
- Re-tiered the 18 non-declared natives by evidence strength (A explicit line 9 / B related-only
  4 / C no parent line 5) instead of asserting parents; added the 2026-12-15 bulk-attach fact
  (22 `sub_issue_added` events), #2884 open-but-landed, and the #2703/#2823 rule-12 contradiction.
- Made Slice 2 precise: the 404 swallow (`check-closure-targets.py:241-243`) is pinned by
  `tests/test_check_closure_targets.py:581-589`, so the slice inverts a tested choice; 403/5xx
  already fail closed (`:245`). Anchored Slice 3 to `docs/architecture/*-CLOSEOUT*` (#3092
  emptied `docs/planning/`); expanded Slice 4's gate list to 14 verified scripts.
- Cross-checked mechanically: table = exactly the 18 natives, missing = exactly the 7 unlinked
  declared children, seeded ranges #3064–3069/#3074–3080/#3081–3087 match
  `epic-slice-issues-created.json`, md/json slugs+priorities agree.

## What worked
- `uv run pytest tests/test_check_closure_targets.py -q` → 63 passed, 1 warning.
- `uv run python scripts/check-doc-links.py` → 0 broken; `check-backlog-consistency.py` → OK
  167 items; `python3 scripts/check-retired-guidance.py` → ok 528 files; `python3
  scripts/check-merge-markers.py` → ok (post-merge); `uv run ruff check .` → All checks passed;
  `uv run ruff format --check .` → 5068 files already formatted (drop from 8058 is develop's
  #3092 cleanup of 2,797 `docs/testing` files; HEAD tracks exactly 3 files more than develop).
- JSON contract asserted: 5 items, keys exactly {slug,title,p}, kebab slugs, unique, no
  collision with the seeded-issues ledger.

## What didn't
- No `check-*.log` verifier files exist in `/home/dev/maistro/jobs/ebddada6…/` (driver ran no
  deterministic checks) — "not found; skipped"; evidence above was executed by me.
- My first two tier-table verification scripts were wrong (regex captured parent numbers after
  `→`, then required a parenthetical on every tier cell); fixed the checker, not the document.
- #2888/#2889/#2890 (M3-F) have no parent line anywhere and the #453 body has no M3-F
  paragraph — recorded as Tier C owner decision, not resolved.

## What might work next
- Supervisor: validate `epic-453-slices.json`, seed the 5 slices, record them in
  `docs/planning/epic-slice-issues-created.json` (outside this lane's diff); owner reviews PR.
- Slice 1 (`epic-453-root-child-attachment`): dispatch now — attach 7 missing, detach 18,
  reparent Tier A (9), confirm Tier B with the owner, record Tier C; dry-run, idempotent.
- Slice 2: start from #2503 C-2/C-3; replace the pinned 404 test with a fail-closed one and
  document why; add 403/5xx pin tests; C-4 fixtures are listed in the plan.
- Owner decisions to request alongside Slice 1: #330, #2884, M3-F parentage; #412/#787/#2884/
  #2703/#2823 state contradictions; Slice 3 report home (`docs/architecture` vs `docs/planning`).


---

<!-- Merged-in retro from a2d6ae9cb1 (#3155, lane L3115): -->

# Attempt retrospective — lane L3115 (epic #3115 decomposition)

## What I tried
- Inspected job dir `/home/dev/maistro/jobs/773b50dc6c01400b99f3a65ad64ae641`: no `check-*.log` files exist (prior attempt died on a gemini provider 400 before any checks; prior `result.json` shows `checks: []`).
- Parsed `dispatch-context.json` (37 sources): epic #3115 body/ACs, sub-issues #3123/#3124/#3125, refs #3114/#62/#53/#459/#3113.
- Grounded every slice in code at head 0857318467: `canonical_store.py` (list_hitl_due 1271-1311, `_CANDIDATE_PAGES` L86, `TERMINAL_SETTLE_QUIET_PERIOD` L82, generic diagnostic 770-775, `terminal_recovery_event` 813-822), `fair_scan.py`, `continuation.py`, `recovery.py`, `attempt_executor.py`, ADR-081226-7248, shipped reachability in `hive-conductor/backend/routes/hitl.py:728`.
- Wrote the two contracted deliverables only: `docs/planning/epic-3115-slices.md` + `docs/planning/epic-3115-slices.json` (5 slices; existing #3123/#3124/#3125 mapped as reconciles-with owners, plus evidence and closeout slices for epic ACs 2 and 3). No product code touched.
- Validation: JSON contract check (5 items, exact `{"slug","title","p"}` keys, kebab slugs, P0-P3), line-anchor grep verification, `uv run python scripts/check-doc-links.py` (900 md files, 0 broken links).

## What worked
- One-shot context extraction from the cached dispatch JSON made zero GitHub API calls necessary.
- The head already contains partial fixes (`_CANDIDATE_PAGES`, quiet period, fair_scan), so slices are framed as proof-first, matching each sub-issue's "required skipped cases cannot establish completion" language.
- `check-doc-links.py` passed both before and after citation fixes.

## What didn't
- The prompt's "check-*.log files" do not exist for this lane — nothing to reproduce; recorded instead of guessing scanner findings.
- Issue line refs point at develop `0c2de7f5`; two of my first-pass citations were off by ~12 lines and were corrected against the head file.

## What might work next
- Supervisor: seed the 5 JSON slices into the backlog, then reconcile each against its existing GitHub owner (#3123/#3124/#3125) per `epic-3115-slices.md` §2 to avoid duplicate issues.
- Implementation lanes: start with slice 1 (`epic-3115-fair-deadline-progress`) and slice 2 in parallel; reuse `fair_scan.py` and #459's PG harness rather than new fixtures.


---

<!-- Merged-in retro from origin/develop eebe672ba4 (#3186, lane L2966): -->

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
