## What I tried
- Froze issue #2866 at HEAD 7e2688872295e51a4c95f90bb0957c8595a7a377 (clean tree, exact starting head per dispatch); base c8580af36f. Job 74704b218eb340479920e6fa7c9a0ad9 again supplied no check-*.log files, so I executed the deterministic battery fresh rather than trusting prior claims.
- Ran: ruff check, ruff format --check, five focused backend suites, four CI gates (suite inventory, api-route-contracts, conductor-permission-matrix, route-permissions), git diff --check.
- Re-proved document claims live from bookmaker.json: five ordered hitl_gates (story→style→character→storyboard→pages), requires_modules (canvas.studio/catalog.books/commerce.fulfillment @1.0.0), seed YAML byte-identity to the POC (sha256 b885181b5b6c423e, 5474 bytes), identity/schema_version/worksurfaces/graph/seed/layout_defaults top-level shape; re-confirmed the AC-1 refusal test names; verified zero frontend/shell files in the branch delta; re-confirmed external PR/issue states from this round's fresh dispatch snapshot (79 sources, 10:13–10:14Z).
- Updated VALIDATION-2866.md (Round 7) and this retro; no production/test edits — the delta vs round 6's head is zero, so no repair evidence exists and none was invented.

## What worked
- Battery all green: ruff check/format passed (8016 files); focused suites **200 passed, 2 warnings in 11.37s**; 21 suites match inventory; 364 handlers / 0 canned; 52 API / 23 UI permission matrix; 43 declared route permissions, none new; diff check clean.
- AC-3 live evidence at this head: hitl_gates = ['story_gate','style_gate','character_gate','storyboard_gate','pages_gate']; requires_modules = canvas.studio@1.0.0 + catalog.books@1.0.0 + commerce.fulfillment@1.0.0; seed 5474 bytes sha256 b885181b5b6c423e, byte-identical to packages/maistro-canvas/frontend/server/templates/dragons_new_friend.yaml.
- Structure holds: AC-1 refusals exercised (unknown package, incompatible envelope, unsatisfiable version range, unknown widget, undeclared module widget, unknown node type, cycles, dangling/unreachable edges, route auth refusals); zero frontend/shell files in branch delta.

## What didn't
- External blockers unchanged in the fresh dispatch (captured 2026-12-14T10:13Z): #2859 state=open draft=True merged=False; #2861/#2863/#2864/#2865 state=open. AC-4 and the finalized-PDF DoD cannot be validated in this lane; re-running the battery cannot implement other lanes' work.
- Driver check evidence was again absent, so this round also consumed its budget on re-validation instead of new behavior.

## What might work next
- Owning lanes land #2859 shell and #2863/#2864/#2865 package integrations using existing canonical authorities; do not fake registration in BookMaker tests.
- After those land: merge develop into this branch, re-run the focused suites plus the integrated package suites, and validate import → approved book → finalized PDF → export/re-import losslessly against real canonical state (including shell geometry/accessibility per AC-4).
- If the supervisor wants durable progress from this lane before then, the only honest increment is documentation/evidence consolidation — the in-lane slice (schema, import/export doors, BookMaker data, tests) is already merge-ready as a handoff.
