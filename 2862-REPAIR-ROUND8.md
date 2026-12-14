# Issue #2862 — bounded repair round 8

## Frozen scope and starting state
- Only issue #2862, starting HEAD 02bd617e4da32ae7aea1741735a6c2572ca29f38; develop base 09ad85d61ee53730151f1b757bcb3cb027c3f643.
- Initial `git log --oneline -20` shows substantial prior implementation and repeated validation-only commits; `git diff --stat` empty. No incoming changes to salvage.
- Snapshot: inspect existing shell gate/host contracts and ADR-120326-b51e; execute the explicitly assigned vulture gate and focused acceptance checks. Only change production code/ledger if failures provide evidence.
- No check-*.log files supplied in this job directory. No GitHub operations or new enumeration of issues/PRs.
- Prior failure diagnosis: repeated attempts could not prove AC1's no-subsystem-pages end state; deletion is constrained by the accepted migration-first ADR. Do not repeat broad cosmetic edits or claim green gates close that gap.
- Ambiguity: CI-repair wording implies vulture failure but provides no failing identities. Treat the exact scanner output as authority, not an instruction to invent ledger changes.

## Results
- `node --test tests/ci/shell-boundary.test.cjs`: 5 passed, including static/dynamic negative fixtures.
- `uv run pytest packages/hive-conductor/backend/tests/test_shell_package_contract.py packages/hive-conductor/backend/tests/test_degraded_mode_surface.py -x -q`: 14 passed (2.40s); existing dependency/serializer warnings only.
- `uv run ruff check .` passed; `uv run ruff format --check .`: 8026 files already formatted.
- Frontend `npm run build` passed, but still emitted Goals 10.38 kB, Backlog 22.75 kB, DagRuns 9.82 kB and DagBuilder 20.89 kB. This freshly reproduces AC1's unresolved scope.
- Frontend `npx playwright test e2e/package-mount-report.spec.ts --reporter=line`: 3 passed (6.0s), real App/router with intercepted auth/health/data. Not a live full-stack deployment claim.
- Actual `npm run build` negative probe: a newly created shell re-export of canvas DesignStudio failed before compilation with `core.shell boundary violation` naming BoundaryProbe2862Round8.tsx. Probe removed in `finally`; no pre-existing files overwritten.
- `check-workspace-retirement.py`: 89 entries match, 78 tolerated importers unchanged. `check-frontend-no-bee-theme.py`: passed. `check-suite-inventory.py`: 21 suites match, 41554 unique identities, zero copied-test duplicates. `check-merge-markers.py`: passed.
- Assigned exact vulture command passed: 1195 reviewed identities -> 1195 findings, unclassified 0, never_allowlist 0. No ledger amendment justified.
- Read accepted ADR-120326-b51e: decision 1 forbids permanent subsystem navigation; decision 7 requires replacement proof before deletion. App.tsx:27-51 still imports subsystem pages, so AC1 remains an actual gap, not a scanner finding.
- No production/test/ledger changes were warranted by the executed checks; no new inventory delta. Existing shell contract tests check manifest/host names, while the browser tests exercise actual route mount decisions.
- One incorrect inspection path (`scripts/check-shell-boundary.cjs`) returned ENOENT; not found, skipped. The adjacent tests identify the real gate at `packages/hive-conductor/frontend/scripts/check-shell-boundary.mjs`.

## Acceptance disposition / handoff
1. AC1: NOT MET. App.tsx:27-51 and fresh build prove compiled subsystem pages remain; complete worksurface tabs/pattern picker/import-export/widget-registry integration UNVERIFIED. Host degraded behavior has 14 focused passing tests. ADR decision 7 prevents speculative deletion merely to shrink build output.
2. AC2/DoD: PROVEN for current relative literal imports, dynamic imports and re-exports: 5 fixture tests, successful production build, and failed actual-build negative probe. Regex gate does not cover computed specifiers or aliases; no blanket coverage claim.
3. AC3: PROVEN at contract/browser seam: 14 backend tests + 3 real-App browser tests; live deployment integration UNVERIFIED.
4. AC4: automated branding gate passed; exhaustive deployment copy audit UNVERIFIED.
5. AC5: retirement consistency PROVEN (89 entries). No production authority changed this round; exhaustive pre-existing route/store/auth equivalence UNVERIFIED.

Verdict NEEDS-REPAIR: no reproducible vulture defect exists to repair, while AC1 remains incomplete. The next implementation should extract remaining subsystem UI through existing module/package contribution seams and prove contextual replacements before retiring routes; this must not create another registry/store/auth authority. Hosted CI remains UNVERIFIED. No issue/PR mutations performed.

Progress: checked 1, done 0, skipped 0, errors 0; partial validation committed. Prior round evidence is preserved unchanged in 2862-VALIDATION.md and prior retrospective in starting commit 02bd617e4d.
