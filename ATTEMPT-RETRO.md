## What I tried
- Sole frozen item: #2724, HEAD 8523f3dabf427f70e881ab7a6c1d6eb54696f58c; read supplied dispatch, ledger, production composition/continuation and adjacent tests, accepted canonical-settlement and Hybrid ADRs.
- Initial git log/diff/status proved preserved prior implementation and clean tree. Earlier retro remains in commit 8523f3dabf; no uncommitted work was discarded.
- Added docs/testing/issue-2724-repair-693842f8.md recording scope, fresh validation, acceptance limits and owner handoff.
- Executed uv run ruff check ., ruff format --check ., CI-exact vulture, certification --require-admissible and --gate, suite inventory, focused certification/vector/OIDC/gateway/continuation tests and core/product HITL regressions.
- Changed no production code, tests or quality ledger: executed checks found no repairable scanner defect.

## What worked
- Ruff and formatting exit 0; vulture exit 0, 1196 reviewed = 1196 findings, zero unclassified/never_allowlist; inventory exit 0, 21 suites.
- Focused pytest pack: 262 passed, 1 xfailed; core HITL/verdict regressions 39 passed; product HITL selection 90 passed, 5459 deselected.
- Preflight exit 0: ADMISSIBLE 9/9, certified=False. Production adapter still calls canonical settle_interaction before gateway audit persistence.
- Bounded validation avoids repeating prior full-service reconstruction without new owner evidence.

## What didn't
- Strict --gate exits 1 with "admissible=True, certified=False"; ledger exit_ready=false and candidate_sha=null. This is required refusal, not a gate bug.
- No check-*.log files exist in the supplied job directory; driver claims could not be independently inspected.
- Initial guessed vector test path returned "No such file or directory (os error 2)"; corrected to root tests path before execution. Initial ADR read returned "ENOENT: no such file or directory"; resolved existing filename and read it.
- AC4 and whole-path deployed AC1/AC2/DOD remain UNVERIFIED: no fresh hosted candidate CI or email/Entra/Google/UI/exact-effect signing evidence available. Real-PG legs were not re-executed this bounded round. Local MFA/vector passes do not certify exact-effect signing.

## What might work next
- Owner supplies exact-candidate hosted CI plus deployed/provider test-bed positive/negative UAT covering delivered email, both identity providers, scoped UI, policy-required exact-effect signing and canonical continuation.
- Run required real-PG/restart/replica legs at that candidate, populate truthful evidence only, then run strict --gate.
- Do not weaken gates or alter a balanced debt ledger; avoid another identical local-only certification attempt without new inputs.
