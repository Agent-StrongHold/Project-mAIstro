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

---
## Historical appendices (full text preserved in git history)
- **L2885 stacked dependent-Run decisions verify round** (develop `b186f8b8f5`, #2901): resolved prior in-progress merge of #2905 (`d47c626ac6`); merged-tree verify FAIL `_generated_from is '1629 production modules', walk says '1630'` root-caused by module-set enumeration (union == develop's + branch's new module); sanctioned fix was full `capture-baseline-provenance.py --mode capture` (never `--only`) → committed `4a3a72bf2b`; full battery green (ruff 8036 files, `test_stacked_run_decisions.py` 16 passed, fleet_comms 90 passed, tests/ tree 7376 passed/141 skipped, hive backend 5444 passed/122 skipped, capture-provenance 37 passed traced and untraced, stale-baselines/capture-verify/suite-inventory/vulture 1195→1195/diff-coverage ok with CI argv). AC→test mapping re-confirmed (AC1 L177, AC2 L207/L245/L281, AC3 L412+L467, AC4 L372 + route 409 + TSX L188/L175, AC5 L513+L881/L936).
- **L2889 wallet-balance-model repair round 3** (develop `2d35c37280`, #2905): re-validated `c41c0564ea`'s fix (`28fbc3e8bd`) with CI argv — ruff I001/format/stale-baseline verify fixed; reachability baseline re-derived via full capture (`--only` capture DROPS other inventory rows — caught by row-count diff, not taken); all gates + suites green. Gotcha: `uv sync --locked --extra dev` alone lacks `maistro_bootstrap`/pyright/xenon for gate parity — CI installs `--all-extras`.
- **L2885 verify/CI-repair round @ 1d8996fd96**: reproduced CI's 40.7s traced > 30s ceiling deterministically; fixed with `@pytest.mark.timeout(120)` (documented pattern, `tests/test_credential_authority.py:63`).
- **L2885 repair round 1** (`9bf24e1bc5`): ADR-081226-7248 outbox reconciliation, 4 falsified regressions. **L2884 round 2** (`330ca84812`): stale-baseline capture tooling + gate wiring.
- Environmental note carried by L2885: `test_prod_postgres_probe_live.py::test_first_boot_ready_only_after_init_completed` failed once under host load then passed in isolation; with the producer's env all 3 legs skip — live-Docker readiness window, not branch-caused.
