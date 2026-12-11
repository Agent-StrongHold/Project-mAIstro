## What I tried

- Preserved committed salvage at e5d20deeaf24124ef72085a23a4afe5ae367a5d6; clean starting tree. Froze scope to #2724 and read dispatch evidence, instructions, Accepted ADR-077 and Proposed federation/interaction context.
- Ran CI-exact Vulture first: 1196/1196, so no guessed scanner repair or ledger edits.
- Added 11 real-JWKS regression cases in existing core/server OIDC suites and inventory note `docs/testing/inventory-notes/2724-a10-oidc-claim-integrity.md`.
- Fixed only `packages/maistro-core/src/maistro/interactions/oidc.py`: preserve opaque signed subject; require literal JSON true for verified-email evidence.
- Wrote command/results/AC limits in `docs/testing/issue-2724-repair-e5d20dee.md`; retained existing canonical settlement and authority.

## What worked

- Regression-before: 10 failed, 1 passed. Distinct signed subjects obtained HTTP 200/201 before repair, and now receive uniform 404 with no consumed use; legitimate recipient still resolves.
- Fresh PG18 container, empty-to-077 migration, actual RSA/JWKS verifier + HTTP + PG lifecycle pack: 136 passed, zero skipped; repeated 136/0 at committed implementation SHA `93d4985fad5f950d40346afd5857c87e28e1504f`. Stopped only the issue-specific container afterwards; data retained.
- Broader durable-runs/server API/certification/vector regression: 1984 passed, 93 skipped, 5 xfailed (PG legs separately executed, not claimed from skips).
- Hive invitation lifecycle: 43 passed. Full canonical mypy source list: 1038 files pass.
- Root Ruff lint/format, Vulture 1196/1196, Radon 124/124, doc links, suite inventory (21 suites, no duplicate evidence) and diff whitespace checks pass.

## What didn't

- Driver `check-*.log` files absent; prior verification reports alone were not evidence. Fresh local logs under `/tmp/2724-*.log`, summaries in the report.
- Before repair: `assert 200 == 201` in the test expecting both HTTP statuses 404; signed subject whitespace was stripped. `"email_verified": "false"` became True through `bool()`.
- First format check: `2 files would be reformatted`; corrected the two test hunks, full format check then passed.
- Narrow mypy: `Cannot find implementation or library stub for module named "maistro_bootstrap.cli"` plus six related dependency errors. Documented full source-list invocation passed without suppression.
- First committed-head PG replay reused a stale Docker ephemeral port: `ConnectionRefusedError: [Errno 111] Connect call failed ('127.0.0.1', 55540)`. Resolved `docker port` after restart and repeated all 136 tests successfully; no code changes.
- Strict certification command still exits 1: `ADMISSIBLE` / `landed=9/9`, not CERTIFIED. Hosted CI and deployed email/Entra/Google/UI/signing UAT remain UNVERIFIED; lane cannot push or invent that evidence.

## What might work next

- Owner: execute hosted CI and deployed/provider-test-environment whole-path certification at the locally committed repair SHA; include signing, scoped UI, email and real process-restart evidence.
- Preserve false certification ledger and empty claims until every acceptance requirement is actually demonstrated; do not rerun no-op ledger repairs when exact scan is already green.
- Read the focused report for commands, acceptance limits and candidate pin. Existing URL-token-carriage/retention divergences are unchanged, not silently certified.
