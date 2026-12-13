## What I tried
- Frozen scope: #2724, HEAD 4d199a025d70577e5bfe0788d6bbfffdc8cb17b4, base f5bf1e6b1dc84d5b5bb351abf42c9e90b321fe15; job d8271c33daf547e28add29db6f5dc874. Initial log/diff/status showed a clean tree; preserved all prior implementation.
- Read supplied dispatch issue, prior result.json, accepted ADR-083026-6c72, canonical_settlement.py and adjacent HTTP/PG tests. No remote enumeration or mutations.
- Changed only ATTEMPT-RETRO.md and docs/testing/issue-2724-current-attempt.md. Chose bounded acceptance checks rather than repeat full scans as a substitute for owner evidence.
- Ran CI-exact vulture, ruff check/format, strict certification, focused PG/shipped-door/restart/adversarial tests, internal HITL regression and suite inventory, all Python via uv run with 1200-second timeouts.
## What worked
- Vulture: 1196 reviewed identities / 1196 findings, unclassified 0; ruff check and format pass (8094 files). No actual finding justifies production or ledger repair.
- Docker-inspected retained PG container connection, asyncpg verified revision 077; MAISTRO_REQUIRE_PG_LEGS=1 pack passed 146 tests, zero skipped.
- Focused certification/vector/gateway/core HITL pack: 307 passed, 1 xfailed; hive-conductor hitl-or-interaction pack: 169 passed. Suite inventory: 21 suites, 41618 identities, no duplicates.
- Existing canonical forwarding delegates to DurableRunStore; no alternate lifecycle authority introduced. No tests changed, so no inventory delta required.
## What didn't
- Job directory has no `check-*.log` files; driver validation cannot be inspected.
- `uv run python scripts/check-external-interaction-certification.py --gate` exited 1, reporting "#2724 ADMISSIBLE at 4d199a025d70577e5bfe0788d6bbfffdc8cb17b4: landed=9/9 missing=none" but not certified. Ledger is exit_ready=false, candidate_sha=null, claims={}.
- Scope-level deployed email/Entra AND Google/browser UI/exact-effect-signing UAT and exact-candidate hosted CI remain UNVERIFIED. Local tests and source scans cannot produce those artifacts; lane cannot push. Prior attempts stalled at this same owner boundary, not an evidenced code defect.
## What might work next
- Release owner supplies completed green hosted CI at the exact candidate and deployed email → Entra AND Google → scoped UI → policy-required exact-effect signing → canonical continuation positive/negative UAT.
- Then record truthful pinned claims, rerun fail-loud real-PG legs and strict certification. Do not bank missing evidence, weaken gates or repeat local-only rounds hoping for release certification.
- Checked=1, done=1 bounded assessment, skipped=0 issues, unexpected errors=0; issue remains BLOCKED, not integration-ready.
