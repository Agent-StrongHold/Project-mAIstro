## What I tried
- Frozen scope: issue #2724 only; HEAD bc868b65c29e92eaf4280b0c1c32b46b4e08b0df, base c2053468724546f43a5488556ae0bb4ea11d3267; supplied job 0a22d7cb61934ef8afcd9b1849ec9395 dispatch only. No remote enumeration, pushes or GitHub mutations.
- Ran git log --oneline -20, git diff --stat, git status --short: clean starting tree; preserved prior implementation. Earlier rounds stopped at owner-side certification, not demonstrated dead code. Smallest honest deliverable is this fresh validation/handoff, not another speculative repair.
- Read repository instructions, accepted ADR-081226-69ee and ADR-083026-6c72, proposed ADR-120826-b7f4 (not treated as accepted), canonical_settlement.py and adjacent forwarding tests. No conflicting execution model introduced: canonical store remains authority.
- Read exact issue ACs and new primary-issue comments in dispatch-context.json: additions since 09:20Z are prior-lane start/block/retro records, not deployed whole-path UAT. Read certification ledger and prior validation report; did not assume historical green claims prove this candidate.
- Changed only ATTEMPT-RETRO.md. No tests added/removed; no inventory delta needed. No ledger/grant edits.

## What worked
- Fresh uv run ruff check . and uv run ruff format --check .: passed, 8071 files formatted.
- Required CI-exact uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*': passed, 1196 reviewed identities = 1196 findings; unclassified 0. No unbanked identity to repair or amend despite permission for this round.
- uv run python scripts/check-external-interaction-certification.py --require-admissible: exit 0, ADMISSIBLE 9/9; --gate: exit 1, certified=False. Logs /tmp/2724-preflight-0a22.log and /tmp/2724-gate-0a22.log. Preflight explicitly disclaims deployed-system, real-PG and live-provider certification.
- uv run pytest packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py -x -q: 45 passed.
- uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py packages/maistro-core/tests/graph/durable_runs/test_hitl_settlement.py -x -q: 273 passed, 1 xfailed. AC1/AC2 local vectors exercised; AC3 canonical internal HITL settlement regression freshly green (85 tests). Tests do not substitute for deployed whole-path evidence.
- uv run python scripts/check-suite-inventory.py: 21 suites match, no duplicate evidence. git diff --check: passed.

## What didn't
- No check-*.log exists in the supplied job directory; driver execution claims cannot be verified here.
- Strict certification reports "certified=False" and exits 1. docs/testing/issue-2724-certification-evidence.json:5-6 retains "exit_ready": false and "candidate_sha": null; claims remain empty. This is expected refusal, not an implementation failure to bypass.
- AC1/AC2 deployed lifecycle and real-PG behavior at this candidate remain UNVERIFIED in this round; prior PG results are historical evidence only. Reference-store reconstruction remains the documented strict xfail, not durable-restart certification.
- AC4 exact local tested SHA is recorded above, but hosted CI plus deployed email -> Entra/Google -> scoped UI -> policy-required exact-effect signing -> canonical continuation positive/negative UAT remain UNVERIFIED. No such owner artifacts were supplied; this lane cannot push or manufacture deployed-provider evidence.
- DOD merged/certified production whole-path is UNVERIFIED. No production defect demonstrated by the executed checks; no cosmetic repair or passing-ledger amendment made.

## What might work next
- Release owner supplies hosted CI and deployed whole-path positive/negative UAT for both providers at an exact candidate SHA, then record genuine claims and require --gate exit 0 plus a fresh required-PG battery at that candidate.
- Stop re-dispatching the unchanged lane without owner artifacts or an actual failing command; local repeats cannot create deployed certification. Preserve fail-closed semantics and do not reclassify loopback tests as deployment.
- Checked=1; done=0 certified; skipped=0; errors=0 unexpected; next=owner certification artifacts. BLOCKED; this local commit is handoff only, never integration approval.
