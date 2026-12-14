## What I tried
- Preserved clean starting HEAD 0122cb7848 and prior implementation; froze scope to issue #2866 and the supplied dispatch snapshot. No driver check-*.log files existed.
- Read repository instructions, accepted ADR-081226-69ee / ADR-081226-9944, pattern service/routes/data/tests and adjacent Home route tests.
- Added four regression cases in backend/tests/test_workspace_patterns.py and an inventory note; repaired routes/patterns.py and services/workspace_patterns.py.
- Ran failing-before regression commands, focused pytest, root ruff check/format check, suite inventory, API route contracts, permission matrix and git diff --check.
- Recorded detailed acceptance mapping and limitations in VALIDATION-2866.md; did not expand into other issues or mutate GitHub.

## What worked
- Malformed pattern documents now answer 422 instead of escaping the HTTP adapter; tests verify user layout and import records remain unchanged.
- Identical imports now create separate Workspace-owned canonical templates; tests prove catalog discovery, byte-stable export, and refusal of cross-Workspace legacy references.
- Final focused battery: 200 passed (38 pattern + 162 adjacent tests), /tmp/2866-final-focused.log.
- Root lint and format passed (7988 files); inventory passed (5587); API contracts passed (364 handlers); permission matrix passed (52 API entries, 23 UI mutations).
- Canonical stores and execution model preserved; no parallel scheduler or authorization authority introduced.

## What didn't
- Before repair: "pydantic_core._pydantic_core.ValidationError: 1 validation error for PatternDocument" escaped the actual import route; /tmp/2866-regression-before.log.
- Before template repair: "AssertionError: assert 'test.studio.graph' != 'test.studio.graph'" proved Workspace identity collision; /tmp/2866-workspace-before.log.
- Initial new layout assertion compared synthesized unsaved timestamps; seeded a persisted user row instead. One format-check failure was corrected before the final clean run.
- Actual BookMaker HTTP import still refuses 422 naming "canvas.studio" (test_workspace_patterns.py:724); missing package integration prevents the PDF DoD.
- AC-4 remains UNVERIFIED: supplied #2859 is open/draft/unmerged; this delta has no shell/visual-regression implementation. AC-2 also lacks materialized worksurface tabs.

## What might work next
- Land #2859 shell and owning #2863/#2864/#2865 package integrations; validate canonical-state visuals and import → approved book → finalized PDF → export/re-import.
- Re-import legacy cross-Workspace pattern records to obtain correctly scoped templates; no migration was attempted here.
- Run broader backend/core suites and relevant integration/visual checks after those dependencies land; do not treat prior retrospective claims as fresh evidence.
