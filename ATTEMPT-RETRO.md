## What I tried
- Froze issue #2866 at HEAD 080618b64a and base c8580af36f; preserved existing implementation and clean incoming worktree.
- Read AGENTS.md, accepted ADR-081226-69ee/9944, supplied dispatch snapshot, production pattern service/routes, adjacent tests and both inventory notes.
- Ran root ruff check/format check, five focused backend suites, four CI gates and git diff --check with long timeouts.
- Updated VALIDATION-2866.md; no production/test edits because no new repair was evidenced within this lane.

## What worked
- Fresh focused tests: 200 passed in 11.75s, including actual mounted authenticated import/export and BookMaker refusal.
- Ruff check passed; format check: 8016 files already formatted.
- Suite inventory passed: 21 suites, backend 5588; existing +34/+4 notes unchanged since no tests changed.
- API contracts passed: 364 handlers, 0 canned; permission matrix: 52 API/23 UI; route permissions: 43 declared, none new; diff check clean.
- Tests prove five ordered human gates and verbatim repository POC YAML; service retains canonical template/layout authorities.

## What didn't
- No driver check-*.log files were supplied; previous validation claims were not used as current proof.
- Actual BookMaker HTTP import still returns 422 with "canvas.studio" (test_workspace_patterns.py:724); finalized PDF flow cannot be demonstrated.
- Service workspace_patterns.py:59–68 explicitly defers worksurface entities; AC-2 remains partial and AC-4 visual regression is UNVERIFIED.
- Supplied snapshot still records #2859 open/draft/unmerged and #2861/#2863/#2864/#2865 open. Re-running validation cannot implement those dependencies.
- Earlier no-artifact/provider failures do not mean missing code: history contains implementation and repair commits. Starting over would discard useful work.

## What might work next
- Have owning lanes supply shell and canvas/catalog/commerce registrations using existing canonical authorities; do not fake registration in BookMaker tests.
- Then validate real-state shell geometry/accessibility and import → approved book → finalized PDF → export/re-import losslessly.
- Re-run focused suites and relevant integrated package suites after those changes; current verdict is BLOCKED, not merge approval.
