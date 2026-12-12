## What I tried
- Frozen scope: issue #2724 only, assigned worktree, tested HEAD `d0b8d661331e79c918e5a2a728d11a5f56c0a48b`, supplied base `c1ebe17811a90545f90de14710878cd3246d88a4` resolved and confirmed ancestor; clean incoming tree, prior work preserved.
- Read repository instructions, supplied dispatch/issue ACs, previous retro/result, certification harness/ledger, accepted runtime/store/crypto ADRs and Proposed interaction ADR. Inspected shipped verified-principal router, canonical settlement and OIDC test composition.
- Ran ruff check/format, CI-exact vulture, suite inventory, certification preflight/no-argument/strict gates, certification+vectors, focused core and internal HITL packs; required real-PG core/server packs at Alembic 077.
- Reused retained PG18 container `maistro-2724-fe241628-pg`, observed mapped port 55555, stopped in finally, data preserved; no credentials published.
- Updated only `docs/testing/issue-2724-current-attempt.md` and this retro. No new validation file, speculative product repair, test nodes, inventory delta, quality ledger or grants. Local commit is the deliverable, not certification.

## What worked
- CI-exact vulture exits 0: 1196 reviewed identities -> 1196 findings, unclassified 0. No ledger amendment warranted despite repair authorization.
- Ruff check/format exit 0 (8046 files); inventory matches 21 suites / 41339 unique nodes.
- Preflight and no-argument gate exit 0: ADMISSIBLE 9/9, certified=False.
- Fresh tests: 188 passed / 1 xfailed certification+vectors; 50 passed focused core; 90 passed internal HITL; required PG core 31 passed and server 49 passed, zero skips.
- Real-PG server pack exercises shipped RSA/JWKS verification and canonical HTTP continuation/cancellation. Exact commands and AC-by-AC limitations are recorded in the current-attempt entry for job `2fb97172a5404f6481c2ef3581767ec6`.

## What didn't
- Assigned job directory contains no `check-*.log`; driver verification claims cannot be inspected.
- `uv run python scripts/check-external-interaction-certification.py --gate` exits 1; output: `#2724 ADMISSIBLE at d0b8d661331e79c918e5a2a728d11a5f56c0a48b: landed=9/9 missing=none`. Ledger retains `"exit_ready": false`, `"candidate_sha": null`, `"claims": {}`; fail-closed by design, not a reproduced defect.
- Exact-SHA hosted CI and deployed whole-path Entra/Google UAT remain UNVERIFIED. Pool reconstruction is not actual process restart; loopback JWKS is not delivered email, scoped UI or policy-required exact-payload signing.
- Earlier repeated local-only cycles could not obtain those release artifacts. This round finds no evidence supporting speculative code or ledger changes and does not claim every possible local check ran.

## What might work next
- Authorized release operator: publish/pin candidate SHA, obtain hosted CI there, execute Entra AND Google deployed whole-path UAT (email delivery, scoped UI, required signing, real process restart, replay/race and security negatives, canonical continuation).
- Repair actual failures exposed by those runs; record exact-SHA evidence before claiming certification. Keep ledger fail-closed until then.
- Do not repeat unchanged local-only rounds. Resume this lane when missing CI/UAT artifacts or concrete failing logs are supplied; preserve prior implementation and commits.
