# ATTEMPT-RETRO — lane L2962, slice `m8-research-contract-compliance-audit` (issue #2962)

## What I tried
- Confirmed fresh lane: prior result `9dc356ef…/result.json` shows failure at ~1.8s (qwen 429, `checks: []`), tree clean at base `a2d6ae9cb1` — no salvage existed.
- Recovered retired slice scope from git history: `git show 72cb96dd27^:docs/planning/epic-878-slices.md` (Slice 1, P1: audit every `docs/research/` note against the 8-point contract; record gaps; verify README index completeness; audit artifact only, no fixes, no code, no new notes).
- Extracted issue #2962 + epic context from job `dispatch-context.json` (zero GitHub API calls).
- Scripted the audit: enumerated 47 note files vs 37 README index rows (10 orphans, 0 stale); extracted per-note headings, disposition sections, and per-element keyword/line evidence; read ambiguous sections (903 vs 925/928/929 disposition conflict; epic-note tails 880/900/910/912).
- Wrote `docs/planning/epic-878-research-contract-audit.md`: 47-row × 8-column matrix (P/PA/A), per-note line citations, 7 absent + 13 partial findings, cross-note inconsistencies (F10–F12).
- Completed the README index: added 10 rows (880, 884–890, 903, 925) with each note's own disposition, refreshed the summary paragraph (7→14 INCUBATE) and the M8-A prose, linked the audit.
- Gates: scripted index check (47/47 PASS), `check-doc-links.py` (902 files, 0 broken), `ruff check .` (pass), `ruff format --check .` (5069 clean), `check-backlog-consistency.py` (OK), `check-retired-guidance.py` (ok).

## What worked
- One-shot cached dispatch context + git-history scope recovery made the whole lane offline.
- Heading-matrix + targeted line greps resolved all 8 elements for 47 notes with verifiable citations; line numbers were verified against the head files (prior retro's off-by-~12 lesson applied).
- AC2 ("index completeness check passes") was made genuinely true, not asserted: pre-check found 10 orphans, post-check 47/47/0/0 PASS.

## What didn't
- The prompt's "check-*.log files" do not exist in this job dir (`manifest.json` has `checks: []`) — recorded instead of guessing scanner findings.
- Epic note 903's Dispositions section contradicts leaf notes 925/928/929 (WATCH vs INCUBATE); not fixable in this slice (recorded as F10 for the M8-D closeout).

## What might work next
- Slice 2 (`m8-verification-assurance-closeout`): consume findings F1–F3 (884/889/891 trust gaps) for M8-A.
- M8-D closeout slice: reconcile 903's stale D1/D4/D5 rows with the INCUBATE leaf notes (F10), then update the README rows if the leaves change.
- Optionally promote the scripted index check into a `scripts/check-*.py` CI gate in a separate slice (this slice was artifact-only by contract).
