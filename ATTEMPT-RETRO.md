## What I tried
- Sole frozen item: #2724, HEAD 67ede9e3fb834c5c3a4af61d21d545d797b13583, base 45850601b46e9afdbef7790ebf71b769ce264179 (ancestor-verified). Driver supplied no check-*.log (9th consecutive round), so every acceptance check was re-executed in-lane instead of trusting prior claims.
- Full battery: ruff check/format --check, CI-exact vulture (1196=1196), suite inventory (21 suites), certification gate in all three modes (--json report, --require-admissible, strict --gate), focused #2724 pack, real-PG core legs + required server pack, core/product HITL regressions.
- Reused the retained PG18 container maistro-2724-fe241628-pg (port moved to 55560) with MAISTRO_REQUIRE_PG_LEGS=1; alembic current = 077 (head), upgrade no-op.
- Wrote docs/testing/issue-2724-validation-67ede9e3fb83.md, prepended the round entry to docs/testing/issue-2724-current-attempt.md; no production/test/ledger edits.

## What worked
- Every locally-executable check is green at the exact candidate SHA: focused pack 262 passed/1 xfailed; real-PG legs 40 passed 0 skipped (core) and 50 passed 0 skipped (required server pack incl. real-SIGKILL uvicorn restart); HITL 39 core + 90 product; gate preflight ADMISSIBLE landed=9/9.
- The strict gate's exit 1 with certified=False is the required fail-closed refusal while docs/testing/issue-2724-certification-evidence.json honestly holds exit_ready=false / candidate_sha=null / claims={} — verified by re-read, not assumed.
- Quality ledgers balanced (CI-exact vulture 1196=1196, unclassified 0), so no exact-debt amendment was needed or made.

## What didn't
- AC4 and whole-path deployed AC1/AC2/DOD remain UNVERIFIED: hosted CI at a pinned candidate SHA and deployed email/Entra/Google/scoped-UI/exact-effect-signing UAT cannot be produced by a lane that may not push and has no deployed provider test bed. Local loopback OIDC legs are provider test environments, not deployed certification, and must not be represented as such.

## What might work next
- Release owner: supply green hosted CI at an exact candidate SHA and deployed/provider test-bed positive/negative UAT (delivered email, both identity providers, scoped UI, policy-required exact-effect signing, canonical continuation), then run the strict --gate with truthful ledger claims.
- After a future closure claim, re-pin candidate_sha at the merge commit with a fresh battery run (the ledger's own squash-merge warning), keeping exit_ready true only while ancestry holds.
- Do not re-run this lane for another local-only certification round without new owner inputs; the local battery result has been stable across at least four consecutive rounds.
