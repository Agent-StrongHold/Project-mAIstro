## What I tried
- Processed only assigned issue #2864 at c1fecc47aa40; starting worktree clean.
- Read supplied dispatch issue body, check-0..4.log, commerce production/tests, ADR-032 and ADR-081226-6b46, and CI exact-debt workflow.
- Ran all three exact-debt-ledger steps with RATCHET_BASE_REV=b186f8b8f5846073278919dffdf5c220fbb86a3e, plus execution-lifecycle gate.
- Ran root Ruff lint/format, commerce pytest, scoped suite inventory and git diff --check.
- Added REPAIR-2864-JOB-1be1b071.md; updated this retrospective. Preserved inherited implementation and ledgers; no new tests.

## What worked
- Provenance PASS (60 consumers), shipped-surface truth PASS, Vulture PASS (1190 findings, 0 unclassified, commerce-unused-function 0).
- Ruff lint and format PASS; commerce suite 128 passed; inventory confirms 128 unique tests and no duplicates.
- Preflight production code validates both local artifacts and refuses remote URLs; passing shell tests exercise that behavior.
- Verified actual trusted merge-base is 2d35c37280b8, despite supplied develop tip being b186f8b8f584.
- Existing inventory delta +128 accurately matches measured collection; no ledger amendment justified.

## What didn't
- Lifecycle gate exits 1: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Read typo returned `ENOENT: no such file or directory` for packages/commerce/services/commerce.py; corrected source reads use packages/commerce/src/commerce/services/commerce.py.
- Widget tests assert metadata, not authorized action execution; live BookMaker-to-Lulu DoD remains UNVERIFIED because generated PDFs/stub HTTP are not live evidence.
- SecretBackend tests call private `_ensure_client`; service checks `is_configured` before submission, so public secret-only service acceptance is UNVERIFIED.
- Named exact-debt failure was not reproducible. Prior-authorization policy prevents branch-local lifecycle self-approval; no bypass attempted.

## What might work next
- Authorized policy owner separately lands lifecycle approval on trusted develop; rerun unchanged gate against the resulting integration base.
- Add public-service secret-only submission regression coverage and repair lazy credential admission without introducing another authorization path.
- Connect widget actions to canonical authorized Binding/Invocation and add allow/deny tests with required inventory delta.
- Run actual finalized BookMaker artifacts through shell to approved live Lulu sandbox, then verify hosted merge-candidate checks.
