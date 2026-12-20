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
