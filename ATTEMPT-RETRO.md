## What I tried
- Verified assigned clean head a42ad8ad4aba and froze scope to #2810 in REPAIR-2810-NOTES.md; no remote mutations or product changes.
- Inspected supplied dispatch-context.json and check-0..4.log; read proposed ADR-121226-9f2e and accepted containment ADR-082826-51b9, canonical transcript callback and transport regression harness.
- Ran requested exact vulture command, focused backend pytest, Node transport tests, ruff lint/format, security inventory, enumeration, frontend typed-client and suite inventory checks.
- Updated only REPAIR-2810-NOTES.md and this retrospective; no test or inventory delta, no ledger amendment justified.

## What worked
- Exact vulture gate: 1195 reviewed identities / 1195 findings, unclassified 0, never_allowlist 0 against c8580af36f82.
- `uv run pytest packages/hive-conductor/backend/tests/test_voice_live_sessions.py packages/hive-conductor/backend/tests/test_csp.py -x -q`: 66 passed.
- `node --test packages/hive-conductor/frontend/tests/voice-live-transport.test.mjs`: 3 passed (browser I/O doubles).
- `uv run ruff check .` and `uv run ruff format --check .`: passed, 8023 files formatted.
- Security inventory, enumeration and frontend typed-client gates passed; corrected full-path suite inventory passed, 5591 unique identities.
- Supplied base is an ancestor of HEAD; `git diff --check` passed.

## What didn't
- Inventory shorthand `--suite backend/tests` exited 2: "error: no collection recipe for ['backend/tests']". Corrected to `--suite packages/hive-conductor/backend/tests` successfully.
- Primary #2810 body was not found as a dispatch sources entry in bounded inspection; original issue wording remains UNRESOLVED. Used in-tree ADR criteria conservatively.
- ADR-121226-9f2e:116–119 explicitly says "Real-provider walkthrough still required", "Paired device/browser scenario reports not yet collected.", "Real-browser audio-privacy verification still required.", and "Owner ratification outstanding; recommendation cannot be self-accepted."
- Gate C supplied status "in_progress" supplies no canonical-install failure to repair and proves no completion. Deterministic checks cannot establish real-provider/browser/owner evidence.

## What might work next
- Owner: run consented real-provider two-turn, barge-in, text/voice switch and End walkthrough at final SHA, comparing canonical authorized artifacts.
- Collect paired device/browser task reports and real-browser wire privacy/failure-matrix evidence for AC2–AC3.
- Obtain original issue acceptance wording, owner review/ratification against #2809 and completed hosted final-SHA canonical-install evidence.
- Do not rerun unchanged deterministic batteries as a substitute for these external evidence gaps; do not self-accept the ADR or enable default availability.
