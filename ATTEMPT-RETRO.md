## What I tried
- Frozen scope: issue #2724 only, assigned worktree at e0a5ff5012b482124787d01bce1832f41e193be4, base c1ebe17811a90545f90de14710878cd3246d88a4; no remote enumeration or GitHub mutations.
- Initial git log --oneline -20 / diff --stat / status: prior implementation retained, clean tree; no salvage patch needed. Supplied base resolves and is an ancestor.
- Read AGENTS.md, frozen dispatch issue/ACs and relevant prior evidence, supplied prior result, certification script/ledger, accepted ADRs 081426-1f7c, 082826-d9f5, 090726-9a4e and proposed 120826-b7f4.
- Inspected startup verifier/gateway, router identity/assurance enforcement, canonical forwarding and loopback provider-test issuer. OIDC authentication is not exact-payload signing; pool reconstruction is not process restart.
- Ran uv run ruff check .; uv run ruff format --check .; CI-exact vulture scan; certification preflight/no-arg/strict gates; targeted pytest core seams, server composition, internal HITL and certification/vectors; suite inventory. Full commands/results are in docs/testing/issue-2724-current-attempt.md.
- Updated only docs/testing/issue-2724-current-attempt.md and this retrospective; no product, test, ledger or grant edits. No test additions, no inventory delta needed.
- Deliberately reduced the prior broad repeated validation strategy: verify actual supplied failure and focused gates, explicitly leave real-PG and deployed certification unverified instead of restating historical results.

## What worked
- Fresh CI-exact vulture scan: 1196 reviewed identities / 1196 findings, unclassified 0; no ledger amendment justified. Ruff check and format check pass (8046 files).
- Fresh certification preflight: ADMISSIBLE 9/9, certified=False; --require-admissible and CI-exact no-arg exit 0; --gate exits 1 (expected fail-closed).
- Fresh pytest: core OIDC/canonical/principal seams 50 passed; server OIDC/composition 12 passed, 1 skipped; internal HITL 90 passed; certification/vectors 188 passed, 1 xfailed. Suite inventory: 21 suites / 41339 unique identities / zero duplicate evidence.
- Canonical Goal -> Graph -> Run -> NodeRun -> Attempt and settlement forwarding remain unchanged. Prior result.json reports BLOCKED and checks: []; it was not accepted as fresh verification.

## What didn't
- Assigned job directory has no check-*.log files; driver verification is unavailable, not green.
- Historical failed log /home/dev/maistro/jobs/a4641f06211b470f9a4c360004bd6e03/check-1.log says "C901 `lifespan` is too complex (12 > 10)" at packages/hive-conductor/backend/main.py:213. Fresh Ruff passes: historical failure not reproduced.
- Strict gate prints "Verdict: **ADMISSIBLE** (admissible=True, certified=False)" and exits 1; production certification remains unclaimed.
- Server PG leg skipped without configured PG. Real-PG battery was not rerun; previous real-PG claims do not prove this SHA. The xfail documents in-memory reconstruction loss, not production restart evidence.
- Exact-SHA hosted CI and deployed Entra/Google email/UI/signing/restart UAT remain UNVERIFIED; local tests cannot create those artifacts and this lane may not push.

## What might work next
- Authorized release operator: publish/pin candidate SHA, obtain hosted CI there, run deployed Entra AND Google whole-path UAT (delivered email, scoped UI, required exact-payload signing, actual process restart, negative security probes).
- Supply those artifacts or concrete new failing logs to this lane; repair observed defects and rerun required-PG tests before recording any claim. Keep ledger fail-closed until evidence qualifies.
- Do not schedule another unchanged local-only certification round. Progress: checked=1, done=1 focused assessment, skipped=0 issues, errors=0 unexpected failures; certification BLOCKED.
