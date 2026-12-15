## What I tried
- Frozen scope: #2866 only at b5ced7ffc99051cbb44b51319d9aaaa5e425a31b, assigned base 2d35c37280b87e0def8cc9729770f84c404cebfb. Inspected git log/diff/status; initial tree clean, existing implementation preserved.
- Read supplied dispatch-context.json; no check-*.log files supplied. Read repository instructions, accepted ADR-081226-69ee/9944, importer/routes, adjacent tests and existing inventory notes.
- Changed only VALIDATION-2866.md and ATTEMPT-RETRO.md. Prior cycles repeatedly hit external dependencies; chose bounded verification, not a guessed product repair or another full battery.
- Ran five focused backend test files, root ruff check/format, suite-inventory, API-route-contracts, route-permissions, stale-baselines, capture-baseline-provenance --mode verify, git diff --check; separate uv-run production BookMaker import probe.
## What worked
- Pytest: 200 passed, 2 warnings in 6.41s; ruff check passed, 8039 files formatted.
- Inventory: 21 suites match, no duplicate evidence; API contracts: 364 handlers, 0 canned; route permissions: 43 declared, none new; baseline checks verified three artifacts.
- Existing tests meaningfully exercise schema refusals, layout/template/seed persistence, byte-stable generic service/HTTP round trips and membership boundaries. No tests changed, so existing +34/+4 inventory notes remain valid.
- Separate importer probe printed five human gates in Story/Style/Character/Storyboard/Pages order and reproduced the actual dependency refusal without an injected registry.
## What didn't
- Production import: "UnknownPackage: pattern 'workshop.bookmaker' requires package 'canvas.studio', which is not registered". Passing mounted HTTP test at test_workspace_patterns.py:724 independently asserts 422 naming canvas.studio.
- AC-2 remains partial: worksurface materialization deferred at workspace_patterns.py:59–68. Data/schema validity is not runnable BookMaker acceptance.
- AC-3 graph execution, AC-4 canonical visual/consent checks, and finalized-PDF export/re-import DoD remain UNVERIFIED. No safe in-scope repair can replace missing owning-lane integrations.
- Pytest reported dependency deprecations (CallSpec2 and opentelemetry._logs), not test failures.
## What might work next
- Integrate actual #2859 shell contracts and #2861/#2863/#2864/#2865 package dependencies through their canonical authorities; do not fabricate BookMaker widget registrations.
- Then materialize worksurfaces and validate authenticated import → five approvals → finalized PDF → export/re-import plus canonical-state visual regression.
- Avoid another unchanged full-battery cycle. Checked 1, done 0 (full issue), skipped 0, errors 0; retain BLOCKED until reachable dependencies change.
