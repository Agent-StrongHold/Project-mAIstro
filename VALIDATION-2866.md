# Issue #2866 validation checkpoint

- Frozen scope: issue #2866, starting HEAD 0122cb78489085592ff3a234001c93b5994dae5a, supplied dispatch-context.json only; no remote enumeration or integration actions.
- Initial worktree clean; existing implementation commits 310ffee06c and 90caacc547 preserved. Prior attempts produced code but stopped on external shell/PDF dependencies, not lack of implementation.
- No check-*.log files supplied in job 4598ce2c6cfa40abbad0a3f6f5f0c285. Independently validate focused behavior and applicable gates.
- Assumption: this is a writer validation round; do not implement other issues (#2859, #2863–#2865) merely to bypass the reported dependencies.
- Inspection found a concrete candidate defect: routes/patterns.py passes an untyped document to the service, whose Pydantic ValidationError is not among the route's 422 handlers. Add an HTTP regression for invalid schema content and reproduce before repairing.
- Supplied snapshot confirms #2859 open/draft/unmerged and #2861/#2863/#2864/#2865 open. No shell files changed relative to the assigned base.
- Regression reproduced: `uv run pytest .../test_workspace_patterns.py -k invalid_document -x -q` failed with `pydantic_core._pydantic_core.ValidationError: 1 validation error for PatternDocument`. Route now includes ValidationError in its 422 refusal handler. The test initially compared timestamps of freshly synthesized empty layouts; corrected it to persist a user-owned sentinel first, so it compares actual durable state.
- Focused pattern + module registry + home layout + composition runtime + home route suites: 199 passed. Root ruff check and format check passed (7988 files); suite inventory passed (5586); API route contracts passed (364 handlers); permission matrix passed (52 API entries, 23 UI mutations).
- Read accepted ADR-081226-69ee and ADR-081226-9944: templates remain Workspace-wide, imports use canonical stores, no execution authority introduced. AC-4 and the PDF DoD remain unverified; focused tests prove the actual BookMaker import refuses missing canvas.studio, not a usable PDF flow.
- Second reproduced regression: identical imports into two Workspaces reused `test.studio.graph`, since the canonical template content hash excludes workspace_id. New test failed with `AssertionError: assert 'test.studio.graph' != 'test.studio.graph'`. Imported IDs now include Workspace identity, and export checks template ownership. Test proves per-Workspace discovery, byte-stable exports, and refusal of a legacy cross-Workspace template reference.
- Final validation after both repairs: focused suites 200 passed (38 pattern tests + 162 adjacent tests); root ruff check and format check passed; inventory 5587 passed (+34 inherited, +4 this round); API route contracts and conductor permission matrix passed; git diff --check passed. Logs: /tmp/2866-regression-before.log, /tmp/2866-workspace-before.log, /tmp/2866-final-focused.log.

## Acceptance and limits

- AC-1: schema fields and package/widget/version refusals exercised by test_workspace_patterns.py; unsupported schema also refuses 422 over HTTP now. Version requirements retain the registry's same-major minimum rule, not arbitrary range syntax.
- AC-2 PARTIAL: real authenticated HTTP import/export, actual layout authority, graph-template authority, per-Workspace ownership and canonical byte stability proved. No worksurface-tab entity is materialized (service docstring lines 59–69); full BookMaker installation remains unavailable.
- AC-3: data document carries the five ordered human gates and repository POC YAML verbatim; tests pass. Actual graph execution to a book is UNVERIFIED.
- AC-4: UNVERIFIED: no shell token/geometry or real-state visual-regression implementation in this lane; #2859 remains unmerged in the supplied snapshot.
- DoD: UNVERIFIED: actual BookMaker HTTP import still answers 422 naming canvas.studio; no finalized-PDF/lossless re-import flow can be demonstrated. No BookMaker-specific shell code added.
- Residual compatibility: old import records retain their stored template IDs; cross-Workspace legacy references now refuse export with drift. Re-import creates a correctly scoped template; no legacy data migration attempted. Full backend and core suites were not rerun this round; earlier claims are not adopted as current evidence.
- Progress: checked 1 issue, completed 2 bounded repairs, skipped 0 issues; overall issue BLOCKED on unimplemented product dependencies. Next: land shell and package integrations in their owning lanes, then validate the complete user flow.
