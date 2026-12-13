## What I tried
- Froze #2724 only at assigned HEAD a0cdb783afaadb426af2c51c0d7430735c25237b and base d1564fe1e275096b32e45b025d86ffc549932d8f; ran `git log --oneline -20`, `git diff --stat`, `git status --short`, and resolved both refs/ancestry. Starting tree clean; existing implementation and sync commits preserved.
- Read repository instructions, supplied dispatch issue body/prior result, accepted ADRs 081426-1f7c, 082826-d9f5, 090726-9a4e and Proposed 120826-b7f4; inspected canonical settlement, certification gate/ledger and adjacent HTTP/PG/OIDC tests.
- Prior attempts stalled because local passes cannot supply deployed certification. Changed strategy to bounded acceptance checks and an explicit owner handoff, not speculative code or debt-ledger changes.
- Ran CI-exact vulture, strict certification `--gate`, vector/certification pack, scoped core/server required-PG packs, backend HITL selection, ruff check/format, inventory and diff checks; full commands/outcomes in docs/testing/issue-2724-validation-a0cdb783af.md.
- Reused inspected issue-owned maistro-2724-fe241628-pg (PostgreSQL 18.6, alembic 077), passing credentials privately via environment with MAISTRO_REQUIRE_PG_LEGS=1. No shared stack DB, migration, reset or service restart.
- Changed only the new validation note and this retrospective; prior retrospective remains in starting commit history. No tests added/removed, inventory delta unnecessary. No quality-ledger/grant edits or GitHub mutations.

## What worked
- CI-exact vulture exit 0: 1196 reviewed identities = 1196 findings, unclassified 0. Assigned scanner problem does not reproduce; no ledger amendment justified.
- Vector/certification pack: 188 passed, 1 expected xfail; server pack: 50 passed, 0 skipped, including real loopback OIDC/JWKS, HTTP/PG continuation, independent progress, cancellation and SIGKILL/new-process restart.
- Core selection: 97 passed, 0 skipped, including durable invites, cross-replica settlement races, independent branches, OIDC verification, canonical forwarding and fail-closed human verdicts.
- Internal HITL regression: 90 passed (5459 deselected); combined with internal-door vector, fresh scoped AC3 evidence. Total focused tests: 425 passed, 1 expected xfail.
- `uv run ruff check .`, `uv run ruff format --check .` (8064 files), `uv run python scripts/check-suite-inventory.py` (21 suites), `git diff --check`: exit 0.
- Canonical Goal -> Graph -> Run -> NodeRun -> Attempt unchanged; no parallel authority introduced. Exact tested SHA and AC-by-AC limits are published in the new validation note.

## What didn't
- Strict gate exits 1: `Verdict: **ADMISSIBLE** (admissible=True, certified=False)` at a0cdb783af, 9/9 prerequisite surfaces. Ledger still has `"exit_ready": false`, `"candidate_sha": null`, `"claims": {}` (docs/testing/issue-2724-certification-evidence.json:6-7,46).
- Supplied current job directory contains no check-*.log; driver validation cannot be inspected. Prior result also has `"checks": []`; neither absence is a pass.
- Hosted CI at the exact candidate and deployed email -> Entra/Google -> scoped UI -> policy-required exact-effect signing -> canonical continuation UAT remain UNVERIFIED. Loopback provider tests and OIDC MFA are not that evidence.
- Expected in-memory reconstruction xfail is not durable production certification; real-PG restart passed separately. Test output includes dependency deprecation warnings, not functional failures.

## What might work next
- Release owner supplies hosted CI and deployed whole-path positive/negative UAT for both Entra and Google at an exact candidate SHA, including delivered email, scoped UI, required exact-effect signing and adversarial refusals.
- Populate existing certification ledger only from those artifacts, then require `uv run python scripts/check-external-interaction-certification.py --gate` exit 0 and rerun required-PG legs at that candidate.
- Do not repeat local scans without new owner artifacts or an actual failing command; do not weaken certification, reclassify loopback coverage as deployment, or amend a passing debt ledger.
- Checked=1 issue; done=0 certified; skipped=0 issues; errors=0 unexpected; next=owner certification artifacts. Verdict BLOCKED; local documentation commit is handoff only, not integration approval.
